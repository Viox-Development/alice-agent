"""The account server's HTTP API (#1054): JSON over HTTPS for sign-up, sign-in, devices and the vaults.

Every request that acts for a device is signed by that device: the headers carry the time and a signature over the
method, path, time and body, so a copied access token (or a whole copied request, after a minute) is of no use
without the device's key. Tokens only travel in the Authorization header, never in a URL.

AccountAPI.handle() is the whole API with no sockets, so the tests drive it directly; serve() puts it behind a
threading HTTP server that only listens on the loopback address unless it is given a TLS certificate."""

from __future__ import annotations

import hashlib
import io
import ipaddress
import json
import secrets
import socket
import ssl
import sys
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import TYPE_CHECKING, Any

from alice.account import crypto, pages, passwords, reports, store, vault
from alice.account import envelope as ev
from alice.account import gateway as gw
from alice.account.google_tools import GoogleTools
from alice.account.link import FRESH, Links
from alice.account.web_rules import BASE
from alice.account.settings import Settings
from alice.localhttp import LocalThreadingHTTPServer

if TYPE_CHECKING:
    from alice.account.passkeys import Passkeys
    from alice.account.web import Web

MAX_BODY = 4 * 1024 * 1024
MAX_GET_ITEMS = 64  # items per /v1/vaults/get
MAX_GET_BYTES = 3 * 1024 * 1024  # sealed bytes per /v1/vaults/get: their base64 stays under MAX_BODY
CLOCK_SKEW = 60  # seconds a signed request may be early or late
INVITE_TRIES = 10  # typed invitations of the server's owner, an hour from one address
SIGNUPS_PER_HOUR = 5  # per address
SMALL_BODY = 64 * 1024  # what a request without a session may send: a passkey's answer is the largest
MAX_VALUES = 200_000  # lists, objects and values in one request: JSON takes many times its size in memory
# How long a whole request may take to arrive: this long, and longer for a large one at a slow phone's pace.
REQUEST_TIME, REQUEST_PACE = 30.0, 32 * 1024
MAX_CONNECTIONS = 512  # at once; a device that waits for messages or follows a chat holds one
MAX_FROM_ADDRESS = 100  # of them from one address (many people can share one)
BODIES = 32 * 1024 * 1024  # bytes of large requests in memory at once, all together
BODY_WAIT = 10.0  # seconds a large request waits for its turn
INVITE_TTL = 300.0  # seconds a QR code for a new device stays good
MAX_ITEMS_ANSWER = 3 * 1024 * 1024  # sealed bytes /v1/vaults/items sends at once
LOOPBACK = ("127.0.0.1", "::1", "localhost")


@dataclass(frozen=True)
class Response:
    status: int
    body: Any
    stream: Any = None  # only signed cloud app events; closed by the HTTP writer
    headers: tuple[tuple[str, str], ...] = ()


class _Fail(Exception):
    def __init__(self, status: int, message: str, code: str = ""):
        super().__init__(message)
        self.status = status
        self.code = code  # what the app or the page does about it, where the message alone wouldn't say


def _refused(status: int, error: Exception, code: str = "") -> Response:
    return Response(status, {"error": str(error), **({"code": code} if code else {})})


def load_json(body: bytes) -> Any:
    """The value in a request. ValueError for everything that isn't plain JSON of a sane shape: too many values, too
    deep, a number of thousands of digits, text that isn't Unicode (half a surrogate pair can't be stored or hashed)."""
    text = body.decode("utf-8") or "{}"
    if text.count(",") + text.count("[") + text.count("{") > MAX_VALUES:
        raise ValueError("too many values")
    try:
        value = json.loads(text)
        if "\\u" in text:
            json.dumps(value, ensure_ascii=False).encode()
    except RecursionError:
        raise ValueError("too deep") from None
    return value


def network(address: str) -> str:
    """Whom an address stands for in every limit and in the sign-in list: itself, or the /64 of an IPv6 address, since
    everyone with IPv6 has at least that many addresses to choose from."""
    try:
        ip = ipaddress.ip_address(address.partition("%")[0])
    except ValueError:
        return address[:64]
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            return str(ip.ipv4_mapped)
        if not ip.is_loopback:
            return str(ipaddress.ip_network((int(ip) >> 64 << 64, 64)))
    return str(ip)


def request_message(method: str, path: str, stamp: str, nonce: str, body: bytes) -> bytes:
    """What a device signs ("request") for each call. The nonce makes two identical calls in one second differ,
    since an Ed25519 signature of the same message is always the same. The body is signed as it is, after its
    length, so nothing in it can pass for the lines before it."""
    head = "\n".join([method.upper(), path, stamp, nonce, str(len(body))]).encode()
    return head + b"\n" + body


def sign_request(keys: crypto.DeviceKeys, method: str, path: str, body: bytes, now: float | None = None) -> dict:
    """The headers a device adds to a request (without Authorization)."""
    stamp = str(int(time.time() if now is None else now))
    nonce = secrets.token_urlsafe(16)
    proof = keys.sign("request", request_message(method, path, stamp, nonce, body))
    return {"X-Alice-Device": keys.device_id, "X-Alice-Time": stamp, "X-Alice-Nonce": nonce,
            "X-Alice-Proof": crypto.b64(proof)}


def _digest(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


def _tokens(t: store.Tokens) -> dict[str, Any]:
    return {"access": t.access, "refresh": t.refresh, "access_expires": t.access_expires,
            "refresh_expires": t.refresh_expires}


def _device(d: store.Device) -> dict[str, Any]:
    return {"id": d.id, "name": d.name, "kind": d.kind, "state": d.state, "approved_by": d.approved_by,
            "added": d.added, "last_seen": d.last_seen, "keys": d.keys.to_dict()}


def _blob(value: Any) -> bytes:
    try:
        return crypto.unb64(value)
    except (ValueError, TypeError):
        raise _Fail(400, "Bad data.") from None


def _blobs(value: Any) -> dict[str, bytes]:
    if not isinstance(value, dict):
        raise _Fail(400, "Bad data.")
    return {str(k): _blob(v) for k, v in value.items()}


def _text(body: dict, key: str, limit: int = 1024) -> str:
    value = body.get(key)
    if not isinstance(value, str) or len(value) > limit:
        raise _Fail(400, f"Missing {key}.")
    return value


def _expect(body: dict) -> str | None:
    """A conditional write's expect (#1284): absent for none, "" or a SHA-256 in hex."""
    value = body.get("expect")
    if value is None:
        return None
    if not isinstance(value, str) or (value and (len(value) != 64 or any(c not in "0123456789abcdef" for c in value))):
        raise _Fail(400, "Bad expect.")
    return value


def _keys(body: dict) -> crypto.PublicKeys:
    try:
        return crypto.PublicKeys.from_dict(body["device"])
    except (KeyError, TypeError, ValueError, crypto.CryptoError):
        raise _Fail(400, "Bad device keys.") from None


class AccountAPI:
    app_root: Path | None = None

    def __init__(self, accounts: store.AccountStore, server_keys: crypto.PublicKeys,
                 clock: Callable[[], float] = time.time, on_signup: Callable[[str], Any] | None = None,
                 gateway: gw.Gateway | None = None, settings: Settings | None = None,
                 on_remove: Callable[[str], Any] | None = None, on_empty: Callable[[str], bool] | None = None,
                 on_emptied: Callable[[str], Any] | None = None):
        self.store = accounts
        self.settings = settings or Settings(max_accounts=0, password_signup=True)  # serve.build() gives the server's own
        self.max_accounts = self.settings.max_accounts  # 0 means no limit
        self._on_remove = on_remove  # before an account's rows go: its folder, core and workspace
        self._on_empty = on_empty  # the same for one that starts over: True once they are gone (cloud.empty_account)
        self._on_emptied = on_emptied  # ... and after its rows are gone too: it may be used again
        self.gateway = gateway or gw.Gateway(clock)
        self.server_keys = server_keys
        self._on_signup = on_signup
        self._clock = clock
        self._writes: dict[str, tuple[float, float, float]] = {}  # account: (when, writes left, bytes left)
        self._lock = threading.Lock()
        self.passkeys: Passkeys | None = None  # set by passkeys.enable() when the server has a public_host
        self.web: Web | None = None  # set by serve.build() when [server.web] gives it an address
        self.links = Links(self, self.settings)  # serve.build() makes it again once the public name is known
        self.google_tools = GoogleTools(self)
        self._invites: dict[bytes, tuple[float, str, str]] = {}  # hash of the token: (ends, account, inviting device)

    # -------------------------------------------------------------------------------------------------- plumbing

    def handle(self, method: str, path: str, headers: dict[str, str], body: bytes, address: str) -> Response:
        headers = {k.lower(): v for k, v in headers.items()}
        try:
            if len(body) > SMALL_BODY:
                self.check_size(headers, len(body))
            if path.startswith("/v1/app/"):
                account, device = self._approved(method, path, headers, body)
                if method.upper() == "POST" and path == "/v1/app/api/v1/report":  # kept here, not in the core
                    return Response(200, self.take_report(account, load_json(body)))
                from alice.account.cloud_app import dispatch

                token = headers["authorization"][7:]
                try:
                    return dispatch(self.app_root, account, method.upper(), path, body,
                                    lambda: self.store.check_access(token) == (account, device.id))
                except Exception:  # noqa: BLE001 - a bug in the chat bridge answers 500, never a dropped connection
                    return Response(500, {"ok": False, "error": "Something went wrong on the server.", "code": "internal"})
            route = self._routes().get((method.upper(), path))
            if route is None:
                raise _Fail(404, "Not found.")
            data = load_json(body) if method.upper() != "GET" else {}
            if not isinstance(data, dict):
                raise _Fail(400, "Bad request.")
            answer = route(method.upper(), path, headers, body, data, address)
            return answer if isinstance(answer, Response) else Response(200, answer)
        except _Fail as e:
            return _refused(e.status, e, e.code)
        except store.SignInError as e:
            return Response(401, {"error": str(e)})
        except store.QuotaError as e:
            return Response(507, {"error": str(e)})
        except store.ConflictError as e:
            return Response(409, {"error": str(e)})
        except store.LimitError as e:
            return _refused(429, e, "limit")
        except store.FullError as e:
            return _refused(403, e, "full")
        except store.NameTaken as e:
            return _refused(400, e, "name")
        except (store.AccountError, vault.VaultError, passwords.PasswordError, gw.GatewayError) as e:
            return Response(400, {"error": str(e)})
        except ValueError:  # what load_json refuses
            return Response(400, {"error": "Bad request."})
        except Exception as e:  # noqa: BLE001 - a bug answers 500, never a dropped connection
            print(f"{method.upper()} {path.partition('?')[0][:80]!r} failed: {type(e).__name__}", file=sys.stderr, flush=True)
            return Response(500, {"error": "Something went wrong on the server.", "code": "internal"})

    def check_size(self, headers: dict[str, str], size: int) -> None:
        """May a request with these headers (lower-case names) bring size bytes? Only a signed-in device sends much, and
        that is known before any of it is read."""
        auth = headers.get("authorization", "")
        if size > MAX_BODY or (size > SMALL_BODY and not auth.startswith("Bearer ")):
            raise _Fail(413, "The request is too large.")
        if size > SMALL_BODY and self.store.check_access(auth[7:]) is None:
            raise _Fail(401, "Sign in again.")

    def _routes(self) -> dict[tuple[str, str], Callable[..., dict[str, Any]]]:
        from alice.account import passkeys

        return {
            **passkeys.routes(self),
            **self.links.routes(),
            **self.google_tools.routes(),
            ("GET", "/v1/server"): self._server,
            ("POST", "/v1/totp"): self._new_totp,
            ("POST", "/v1/signup"): self._signup,
            ("POST", "/v1/signin"): self._signin,
            ("POST", "/v1/refresh"): self._refresh,
            ("POST", "/v1/signout"): self._signout,
            ("GET", "/v1/devices"): self._devices,
            ("POST", "/v1/devices/code"): self._approval_code,
            ("POST", "/v1/devices/approve"): self._approve,
            ("POST", "/v1/devices/revoke"): self._revoke,
            ("POST", "/v1/devices/invite"): self._invite,
            ("POST", "/v1/devices/join"): self._join,
            ("POST", "/v1/devices/note"): self._note,
            ("POST", "/v1/report"): self._report,
            ("POST", "/v1/browsers/end"): self._end_browsers,
            ("GET", "/v1/account"): self._account,
            ("POST", "/v1/account/ways/remove"): self._remove_way,
            ("POST", "/v1/account/web"): self._web_access,
            ("POST", "/v1/account/delete"): self._delete_account,
            ("POST", "/v1/account/reset"): self._reset,
            ("GET", "/v1/signins"): self._signins,
            ("GET", "/v1/vaults"): self._vaults,
            ("POST", "/v1/vaults/create"): self._create_vaults,
            ("POST", "/v1/vaults/keys"): self._add_keys,
            ("POST", "/v1/vaults/items"): self._items,
            ("POST", "/v1/vaults/list"): self._item_list,
            ("POST", "/v1/vaults/get"): self._get_items,
            ("POST", "/v1/vaults/put"): self._put,
            ("POST", "/v1/vaults/delete"): self._delete,
            ("POST", "/v1/vaults/rotate"): self._rotate,
            ("POST", "/v1/vaults/rotate/items"): self._rotate_items,
            ("POST", "/v1/recovery"): self._recovery,
            ("POST", "/v1/recovery/replace"): self._replace_recovery,
            ("GET", "/v1/log"): self._device_log,
            ("POST", "/v1/log/start"): self._start_log,
            ("POST", "/v1/gateway/send"): self._gateway_send,
            ("POST", "/v1/gateway/poll"): self._gateway_poll,
            ("GET", "/v1/gateway/online"): self._gateway_online,
        }

    def _check_proof(self, keys: crypto.PublicKeys, method: str, path: str, headers: dict, body: bytes) -> None:
        stamp = headers.get("x-alice-time", "")
        nonce = headers.get("x-alice-nonce", "")
        if headers.get("x-alice-device") != keys.device_id or not (stamp.isascii() and stamp.isdigit()) or len(stamp) > 12 or not 16 <= len(nonce) <= 64:
            raise _Fail(401, "The request isn't signed by this device.")
        now = self._clock()
        if abs(int(stamp) - now) > CLOCK_SKEW:
            raise _Fail(401, "The device's clock is off; set it to the right time.")
        try:
            proof = crypto.unb64(headers.get("x-alice-proof", ""))
            crypto.verify(keys, "request", request_message(method, path, stamp, nonce, body), proof)
        except (ValueError, crypto.CryptoError):
            raise _Fail(401, "The request isn't signed by this device.") from None
        if not self.store.use_proof(proof, now, 2 * CLOCK_SKEW):
            raise _Fail(401, "This request was already used.")

    def _auth(self, method: str, path: str, headers: dict, body: bytes, proven: bool = False) -> tuple[str, store.Device]:
        """The account and device of a request. proven: its signature was already checked and spent."""
        auth = headers.get("authorization", "")
        found = self.store.check_access(auth[7:]) if auth.startswith("Bearer ") else None
        if found is None:
            raise _Fail(401, "Sign in again.")
        account, device_id = found
        device = self.store.device(account, device_id)
        if device is None:
            raise _Fail(401, "Sign in again.")
        if not proven:
            self._check_proof(device.keys, method, path, headers, body)
        return account, device

    def _approved(self, method: str, path: str, headers: dict, body: bytes) -> tuple[str, store.Device]:
        account, device = self._auth(method, path, headers, body)
        if device.state != "approved":
            raise _Fail(403, "Approve this device first.")
        return account, device

    # ------------------------------------------------------------------------------------------------- device log
    def _device_log(self, method, path, headers, body, data, address) -> dict[str, Any]:
        # A pending device may read the signed log (#1281): the recovery code approves it by adding a log entry
        # that follows the log's head, and the log holds only device ids, public keys, kinds and times, no names
        # and no addresses.
        account, _ = self._auth(method, path, headers, body)
        return {"log": self.store.device_log(account)}

    def _start_log(self, method, path, headers, body, data, address) -> dict[str, Any]:
        account, device = self._auth(method, path, headers, body)
        self.store.start_log(account, device.id, data.get("record"))
        return {}

    # --------------------------------------------------------------------------------------------------- gateway
    def _gateway_send(self, method, path, headers, body, data, address) -> dict[str, Any]:
        account, device = self._approved(method, path, headers, body)
        envelope = data.get("envelope")
        try:
            to = ev.route(envelope)[2]
        except ev.EnvelopeError as e:
            raise _Fail(400, str(e)) from None
        recipient = self.store.device(account, to)
        if recipient is None or recipient.state != "approved" or recipient.kind == vault.SERVER_KIND:
            raise _Fail(400, "No such device in this account.")
        self.gateway.send(account, device.id, envelope, len(body))
        return {}

    def _gateway_poll(self, method, path, headers, body, data, address) -> dict[str, Any]:
        account, device = self._approved(method, path, headers, body)
        wait = data.get("wait", 0)
        if not isinstance(wait, (int, float)) or isinstance(wait, bool):
            raise _Fail(400, "Bad wait.")
        return {"envelopes": self.gateway.poll(account, device.id, float(wait))}

    def _gateway_online(self, method, path, headers, body, data, address) -> dict[str, Any]:
        account, _device = self._approved(method, path, headers, body)
        return {"online": self.gateway.online(account)}

    # ---------------------------------------------------------------------------------------- without a session

    def _server(self, *_args) -> dict[str, Any]:
        from alice import __version__

        return {"version": 1, "keys": self.server_keys.to_dict(), "release": __version__, "link": 1,
                **self.links.offered(), **self.google_tools.offered()}

    def _new_totp(self, *_args) -> dict[str, Any]:
        secret = passwords.new_totp_secret()
        return {"secret": crypto.b64(secret), "text": passwords.totp_secret_text(secret)}

    def _signup(self, method, path, headers, body, data, address) -> dict[str, Any]:
        """A name and a password from the app itself, with an invitation of the server's owner. Everyone else opens an
        account on the sign-in page, with an address they have proven (link.py)."""
        keys = _keys(data)
        self._check_proof(keys, method, path, headers, body)
        invite = self.invitation(data.get("invite"), address) if data.get("invite") else b""
        if not invite and not self.settings.password_signup:
            raise _Fail(403, "New accounts are made on the sign-in page. Update ALICE and choose “Continue with your"
                             " account”.", "closed")
        self.signup_allowed(address, invited=bool(invite))
        account, tokens = self.make_account(
            keys, _text(data, "device_name", 128), _text(data, "kind", 16), address, name=_text(data, "name", 64),
            password=self.store.new_password(
                store.check_name(_text(data, "name", 64)), _text(data, "password"), _blob(data.get("totp_secret")),
                _text(data, "totp_code", 16)), invite=invite)
        return {"account": account, "tokens": _tokens(tokens)}

    def invitation(self, code: Any, address: str) -> bytes:
        """The server owner's invitation a typed code stands for. Refused when there is none, with few tries."""
        if not self.store.attempt("invite", address[:64], INVITE_TRIES, 3600):
            raise store.LimitError()
        found = self.store.invite(code) if isinstance(code, str) and len(code) <= 32 else b""
        if not found:
            raise _Fail(400, "That invitation isn't right, or it was already used.", "invite")
        return found

    def signup_allowed(self, address: str, count: bool = True, invited: bool = False) -> None:
        """May this address make a new account now? Tries count too (count), and what was made is read from the sign-in
        log, so the limit holds across restarts (#1271). Before any password is hashed."""
        if not self.settings.signup and not invited:
            raise _Fail(403, "This server isn't taking new accounts.", "closed")
        if self.max_accounts and self.store.account_count() >= self.max_accounts:
            raise store.FullError()
        if self.store.signups_from(address, self._clock() - 3600) >= SIGNUPS_PER_HOUR or \
                not self.store.attempt("signup", address, SIGNUPS_PER_HOUR, 3600, count=count):
            raise _Fail(429, "Too many new accounts from here; try again later.", "limit")
        if not self.store.attempt("signup-all", "", self.settings.signups_per_day, 24 * 3600, count=False):
            raise _Fail(429, "Too many new accounts were made today; try again tomorrow.", "limit")

    def make_account(self, keys: crypto.PublicKeys | None, device_name: str, kind: str, address: str, *, account: str = "",
                     name: str = "", password: store.Password | None = None, passkey: store.Passkey | None = None,
                     identities: Iterable[store.Identity] = (), invite: bytes = b"") -> tuple[str, store.Tokens | None]:
        made, tokens = self.store.create(keys, device_name, kind, address, name=name, account=account, password=password,
                                         identities=identities, passkey=passkey, most=self.max_accounts, per_hour=SIGNUPS_PER_HOUR,
                                         per_day=self.settings.signups_per_day, invite=invite)
        if self._on_signup:
            try:
                self._on_signup(made)
            except Exception:
                try:  # no half-made account: the next try starts from nothing
                    self.drop_account(made)
                except Exception:
                    self.store.remove_account(made)
                raise
        return made, tokens

    def _signin(self, method, path, headers, body, data, address) -> dict[str, Any]:
        keys = _keys(data)
        self._check_proof(keys, method, path, headers, body)
        account, device, tokens = self.store.sign_in(
            _text(data, "name", 64), _text(data, "password"), _text(data, "totp_code", 16), keys,
            _text(data, "device_name", 128), _text(data, "kind", 16), address)
        return {"account": account, "device": _device(device), "tokens": _tokens(tokens)}

    def _refresh(self, method, path, headers, body, data, address) -> dict[str, Any]:
        tokens = self.store.refresh(_text(data, "refresh"), _text(data, "device", 64), _blob(data.get("proof")))
        return {"tokens": _tokens(tokens)}

    # ------------------------------------------------------------------------------------------ with a session

    def _signout(self, method, path, headers, body, data, address) -> dict[str, Any]:
        _, device = self._auth(method, path, headers, body)
        self.store.sign_out(device.id)
        return {}

    def _devices(self, method, path, headers, body, data, address) -> dict[str, Any]:
        account, device = self._auth(method, path, headers, body)
        if device.state != "approved":
            # A pending device only learns its own state, to see when it gets approved (#1281): the account's
            # device names and times are for approved devices.
            return {"devices": [_device(device)]}
        notes = self.store.notes(account)
        out: dict[str, Any] = {"devices": [{**_device(d), **({"note": crypto.b64(notes[d.id])} if d.id in notes else {})}
                                           for d in self.store.devices(account)]}
        if self.web is not None:  # apart from the devices: they have no keys and stand in no device log
            out["browsers"] = [{"id": b.id, "name": b.name, "kind": "web", "added": b.born, "last_seen": b.used, "ends": b.ends}
                               for b in self.web.browsers.of(account)]
        return out

    def _end_browsers(self, method, path, headers, body, data, address) -> dict[str, Any]:
        """Sign a browser out of ALICE on the web, or all of them (no browser given). No second proof: it only takes away."""
        account, _device_ = self._approved(method, path, headers, body)
        if self.web is None:
            raise _Fail(404, "Not found.")
        self.web.end(account, _text(data, "browser", 64) if "browser" in data else "")
        return {}

    def _web_access(self, method, path, headers, body, data, address) -> dict[str, Any]:
        """May a browser sign in to this account? Opening that door needs a proof of now and a second way to sign in;
        closing it signs every browser out."""
        account, device = self._approved(method, path, headers, body)
        on = data.get("on")
        if self.web is None:
            raise _Fail(404, "This server has no ALICE for the browser.")
        if type(on) is not bool:
            raise _Fail(400, "Bad request.")
        access = self.web.browsers.access
        if on:
            self.links.need_fresh(account, device)
            ways = access.ways(account)
            if not (ways["passkey"] or ways["password"]):
                raise _Fail(400, "Add your fingerprint or a password first: in a browser your e-mail alone isn't enough.", "second")
        access.set(account, on)
        if not on:
            self.web.end(account)
        return {"on": on}

    # An approved device shows a QR code with an invitation and a key of its own making. The new device signs in with
    # the invitation and leaves a note, sealed with that key, with its approval code and fingerprint: the server can't
    # read or forge it, so the owner only has to say yes to the name they see.
    def _invite(self, method, path, headers, body, data, address) -> dict[str, Any]:
        account, device = self._approved(method, path, headers, body)
        self.links.need_fresh(account, device)
        now, token = self._clock(), secrets.token_urlsafe(24)
        with self._lock:
            self._invites = {k: v for k, v in self._invites.items() if v[0] > now and v[2] != device.id}
            if len(self._invites) >= 10_000:
                raise _Fail(429, "The server is busy. Try again in a few minutes.", "limit")
            self._invites[_digest(token)] = (now + INVITE_TTL, account, device.id)
        return {"invite": token, "ends": now + INVITE_TTL}

    def _join(self, method, path, headers, body, data, address) -> dict[str, Any]:
        keys = _keys(data)
        self._check_proof(keys, method, path, headers, body)
        if not self.store.attempt("join", address[:64], 30, 3600):
            raise store.LimitError()
        name, kind = _text(data, "device_name", 128), _text(data, "kind", 16)
        if kind not in ("phone", "desktop", "pc"):
            raise _Fail(400, "Bad request.")
        with self._lock:
            found = self._invites.pop(_digest(_text(data, "invite", 64)), None)
        if found is None or found[0] <= self._clock():
            raise _Fail(410, "That code ran out. Show a new one on the other device.", "gone")
        try:
            device, tokens = self.store.join(found[1], found[2], keys, name, kind, address[:64])
        except store._ForeignDevice:
            raise _Fail(400, store._KEYS_USED_UP) from None
        code = self.store.request_approval(found[1], device.id) if device.state == "pending" else ""
        return {"account": found[1], "device": _device(device), "tokens": _tokens(tokens), "code": code}

    def _note(self, method, path, headers, body, data, address) -> dict[str, Any]:
        account, device = self._auth(method, path, headers, body)
        self.store.set_note(account, device.id, _blob(data.get("note")))
        return {}

    def _report(self, method, path, headers, body, data, address) -> dict[str, Any]:
        account, _device_ = self._approved(method, path, headers, body)
        return self.take_report(account, data)

    def take_report(self, account: str, data: Any) -> dict[str, Any]:
        """An answer the person reported, from a device or from ALICE in a browser (web.py)."""
        try:
            reason, note, answer = reports.clean(data if isinstance(data, dict) else {})
        except ValueError as e:
            raise _Fail(400, str(e)) from None
        self.store.add_report(account, reason, note, answer)
        return {"ok": True, "sent": True}

    # The account itself ------------------------------------------------------------------------------------------
    def _account(self, method, path, headers, body, data, address) -> dict[str, Any]:
        account, device = self._auth(method, path, headers, body)
        asked = self.store.reset_asked(account, device.id)
        out: dict[str, Any] = {"state": device.state, "vaults": bool(self.store.vault_generations(account)),
                               "reset": {"device": asked[0], "at": asked[1]} if asked else None}
        if device.state == "approved":
            out.update(ways=self.store.ways(account), usage=self.store.usage(account), limited=self.is_limited(account),
                       fresh=self.store.fresh(device.id, FRESH), notice=self.settings.notice,
                       offers=self.links.offered())
            if self.web is not None:
                out["web"] = {"on": self.web.browsers.access.open(account), "url": self.web.conf.origin + BASE}
        return out

    def is_limited(self, account: str) -> bool:
        from alice import hosts

        try:
            return self.app_root is not None and hosts.is_limited(account, self.app_root)
        except ValueError:
            return False

    def _fresh_owner(self, method, path, headers, body) -> tuple[str, store.Device]:
        account, device = self._approved(method, path, headers, body)
        self.links.need_fresh(account, device)
        return account, device

    def _remove_way(self, method, path, headers, body, data, address) -> dict[str, Any]:
        account, device = self._fresh_owner(method, path, headers, body)
        kind = _text(data, "kind", 16)
        if kind == "password":
            self.store.remove_password(account, device.id, address)
        elif kind == "passkey":
            self.store.remove_passkey(account, device.id, _text(data, "id", 1400), address)
        else:
            self.store.remove_identity(account, device.id, kind, _blob(data.get("id")), address)
        return {"ways": self.store.ways(account)}

    def _delete_account(self, method, path, headers, body, data, address) -> dict[str, Any]:
        """Everything of the account on this server, at once: its rows here, then its folder, core and workspace."""
        account, _device_ = self._fresh_owner(method, path, headers, body)
        if data.get("sure") is not True:
            raise _Fail(400, "Bad request.")
        self.drop_account(account)
        return {}

    def drop_account(self, account: str) -> None:
        if self.web is not None:
            self.web.forget(account)
        devices = [d.id for d in self.store.devices(account)]
        if self._on_remove:
            self._on_remove(account)
        self.store.remove_account(account)
        for d in devices:
            self.gateway.forget(account, d)

    def empty_account(self, account: str, device: str) -> bool:
        """The second half of starting over (store.begin_start_over): first everything the account keeps outside the
        database, then its rows. False while the first part is still going on; asked again, it goes on from there."""
        if self.web is not None and not self.web.forget(account):
            return False
        gone = [d.id for d in self.store.devices(account) if d.id != device]
        if self._on_empty is not None and not self._on_empty(account):
            return False
        self.store.start_over(account, device)
        if self._on_emptied is not None:
            self._on_emptied(account)
        for d in gone:
            self.gateway.forget(account, d)
        return True

    def _reset(self, method, path, headers, body, data, address) -> dict[str, Any]:
        """Starting over for someone who lost every device and the recovery code (store.ask_reset)."""
        account, device = self._auth(method, path, headers, body)
        action = _text(data, "action", 16)
        if action == "ask":
            return {"at": self.store.ask_reset(account, device.id)}
        if action == "stop":
            self.store.stop_reset(account, device.id)
            return {}
        if action == "start":
            self.store.begin_start_over(account, device.id)
            if not self.empty_account(account, device.id):
                raise _Fail(503, "What the account kept is still being deleted. Try again in a minute.", "wait")
            return {"state": "approved"}
        raise _Fail(400, "Bad request.")

    def _approval_code(self, method, path, headers, body, data, address) -> dict[str, Any]:
        account, device = self._auth(method, path, headers, body)
        return {"code": self.store.request_approval(account, device.id)}

    def _approve(self, method, path, headers, body, data, address) -> dict[str, Any]:
        account, device = self._fresh_owner(method, path, headers, body)
        new = self.store.approve(account, device.id, _text(data, "device", 64), _text(data, "code", 32),
                                 data.get("record"))
        return {"device": _device(new)}

    def _revoke(self, method, path, headers, body, data, address) -> dict[str, Any]:
        account, device = self._approved(method, path, headers, body)
        removed = _text(data, "device", 64)
        target = self.store.device(account, removed)
        if target is not None and target.state == "approved":  # saying no to one that waits needs no second look
            self.links.need_fresh(account, device)
        self.store.revoke(account, device.id, removed, data.get("record"))
        self.gateway.forget(account, removed)
        return {}

    def _signins(self, method, path, headers, body, data, address) -> dict[str, Any]:
        account, _ = self._approved(method, path, headers, body)  # the addresses of every sign-in (#1281)
        return {"signins": [s.__dict__ for s in self.store.sign_ins(account)]}

    def _vaults(self, method, path, headers, body, data, address) -> dict[str, Any]:
        account, device = self._auth(method, path, headers, body)
        held = self.store.signed_vault_keys(account, device.id)
        out: dict[str, Any] = {}
        for n, (generation, rotate) in self.store.vault_generations(account).items():
            _g, wrapped, by, proof = held.get(n, (0, None, "", None))
            out[n] = {"generation": generation, "rotate": rotate, "key": crypto.b64(wrapped) if wrapped else None,
                      "by": by, "proof": crypto.b64(proof) if proof else None}
        return {"vaults": out}

    def _create_vaults(self, method, path, headers, body, data, address) -> dict[str, Any]:
        account, device = self._auth(method, path, headers, body)
        keys = data.get("keys")
        if not isinstance(keys, dict):
            raise _Fail(400, "Bad data.")
        self.store.create_vaults(account, device.id, {str(n): _blobs(w) for n, w in keys.items()},
                                 _blobs(data.get("recovery")), _blob(data.get("verifier")), data.get("record"),
                                 {str(n): _blobs(w) for n, w in (data.get("proofs") or {}).items()})
        return {}

    def _add_keys(self, method, path, headers, body, data, address) -> dict[str, Any]:
        account, device = self._auth(method, path, headers, body)
        self.store.add_vault_keys(account, device.id, _text(data, "device", 64), _blobs(data.get("keys")),
                                  _blobs(data.get("proofs") or {}))
        return {}

    def _held_vault(self, method, path, headers, body, data) -> tuple[str, str]:
        account, device = self._auth(method, path, headers, body)
        name = _text(data, "vault", 16)
        if name not in self.store.vault_keys(account, device.id):
            raise _Fail(403, "This device doesn't hold that vault.")
        return account, name

    def _items(self, method, path, headers, body, data, address) -> dict[str, Any]:
        account, name = self._held_vault(method, path, headers, body, data)
        if self.store.vault_size(account, name) > MAX_ITEMS_ANSWER:
            # One answer with a whole big vault in it, many times at once, would take the server's memory.
            raise _Fail(413, "The vault is too large for one answer; list it and get a few items at a time.", "list")
        return {"items": {k: crypto.b64(v) for k, v in self.store.items(account, name).items()}}

    def _item_list(self, method, path, headers, body, data, address) -> dict[str, Any]:
        """What a vault holds, without the items: a big vault (memory in many chunks) is then read a few at a time."""
        account, name = self._held_vault(method, path, headers, body, data)
        return {"items": {k: {"size": size, "updated": updated, "by": by}
                          for k, (size, updated, by) in self.store.item_index(account, name).items()}}

    def _get_items(self, method, path, headers, body, data, address) -> dict[str, Any]:
        account, name = self._held_vault(method, path, headers, body, data)
        names = data.get("names")
        if not isinstance(names, list) or not 1 <= len(names) <= MAX_GET_ITEMS \
                or not all(isinstance(n, str) and len(n) <= 200 for n in names):
            raise _Fail(400, "Bad data.")
        index = self.store.item_index(account, name)  # sizes first: nothing big is read just to be refused
        if sum(index[n][0] for n in set(names) if n in index) > MAX_GET_BYTES:
            raise _Fail(413, "Too much at once; ask for fewer items.")
        found = self.store.items(account, name, names)
        return {"items": {k: crypto.b64(v) for k, v in found.items()}}

    def _charge_write(self, account: str, size: int) -> None:
        """Count one vault write of size sealed bytes against the account's budgets (store.VaultLimits), each a
        bucket that fills up again evenly over its period. The quota caps what an account keeps; this caps how hard
        it can work the disk by writing and deleting the same items again and again."""
        limits = self.store.limits
        most_writes, most_bytes = float(limits.vault_writes_per_minute), float(limits.vault_write_bytes_per_hour)
        now = self._clock()
        with self._lock:
            then, writes, size_left = self._writes.get(account, (now, most_writes, most_bytes))
            elapsed = max(0.0, now - then)
            writes = min(most_writes, writes + elapsed * most_writes / 60)
            size_left = min(most_bytes, size_left + elapsed * most_bytes / 3600)
            if writes < 1 or size_left < size:
                self._writes[account] = (now, writes, size_left)
                raise _Fail(429, "Too many writes to the vaults; try again in a few minutes.")
            self._writes[account] = (now, writes - 1, size_left - size)

    def _put(self, method, path, headers, body, data, address) -> dict[str, Any]:
        # Approved first (the store checks it again): a pending device must not spend the account's write budget.
        account, device = self._approved(method, path, headers, body)
        sealed = _blob(data.get("data"))
        self._charge_write(account, len(sealed))
        self.store.put_item(account, device.id, _text(data, "vault", 16), _text(data, "name", 200), sealed,
                            _expect(data))
        return {}

    def _delete(self, method, path, headers, body, data, address) -> dict[str, Any]:
        account, device = self._approved(method, path, headers, body)
        self._charge_write(account, 0)
        self.store.delete_item(account, device.id, _text(data, "vault", 16), _text(data, "name", 200), _expect(data))
        return {}

    def _rotate(self, method, path, headers, body, data, address) -> dict[str, Any]:
        account, device = self._auth(method, path, headers, body)
        generation = data.get("generation")
        if not isinstance(generation, int):
            raise _Fail(400, "Bad data.")
        self.store.rotate(account, device.id, _text(data, "vault", 16), generation, _blobs(data.get("keys")),
                          _blobs(data.get("items") or {}), _blob(data.get("recovery")), _blobs(data.get("proofs") or {}),
                          staged=data.get("staged") is True)
        return {}

    def _rotate_items(self, method, path, headers, body, data, address) -> dict[str, Any]:
        """Some items of a vault that is moving to a new key (store.stage_items)."""
        account, device = self._approved(method, path, headers, body)
        generation, given = data.get("generation"), data.get("items")
        if not isinstance(generation, int) or not isinstance(given, dict) or not 1 <= len(given) <= 256 \
                or not all(isinstance(v, dict) for v in given.values()):
            raise _Fail(400, "Bad data.")
        items = {str(k): (_blob(v.get("data")), _blob(v.get("base"))) for k, v in given.items()}
        self._charge_write(account, sum(len(d) for d, _base in items.values()))
        self.store.stage_items(account, device.id, _text(data, "vault", 16), generation, items)
        return {}

    def _recovery(self, method, path, headers, body, data, address) -> dict[str, Any]:
        account, device = self._auth(method, path, headers, body)
        held = self.store.recovery_keys(account, device.id, _blob(data.get("verifier")), data.get("record"))
        return {"vaults": {n: {"generation": g, "recovery": crypto.b64(w)} for n, (g, w) in held.items()}}

    def _replace_recovery(self, method, path, headers, body, data, address) -> dict[str, Any]:
        account, device = self._fresh_owner(method, path, headers, body)
        self.store.replace_recovery(account, device.id, _blobs(data.get("recovery")), _blob(data.get("verifier")),
                                    data.get("record"))
        return {}


# ------------------------------------------------------------------------------------------------------- serving

class _Timed(io.RawIOBase):
    """A connection to read a request from that has only so long to arrive whole. A timeout for each read alone would let
    a client that sends one byte a minute keep a thread, and its request's memory, for days."""

    def __init__(self, sock: socket.socket, seconds: float, after: float):
        self._sock, self._after = sock, after
        self._ends = time.monotonic() + seconds

    def more(self, size: int) -> None:
        self._ends += size / REQUEST_PACE

    def readable(self) -> bool:
        return True

    def readinto(self, buffer: Any) -> int:
        left = self._ends - time.monotonic()
        if left <= 0:
            raise TimeoutError("the request took too long to arrive")
        self._sock.settimeout(left)
        try:
            return self._sock.recv_into(buffer)
        finally:
            self._sock.settimeout(self._after)


class _Crowd:
    """How many requests are here at once, from whom, and how much of them is in memory."""

    def __init__(self) -> None:
        self._cond = threading.Condition()
        self._from: Counter[str] = Counter()
        self._bytes = 0

    @contextmanager
    def place(self, address: str) -> Iterator[bool]:
        with self._cond:
            free = self._from[address] < MAX_FROM_ADDRESS
            self._from[address] += 1
        try:
            yield free
        finally:
            with self._cond:
                self._from[address] -= 1
                if not self._from[address]:
                    del self._from[address]

    @contextmanager
    def body(self, size: int) -> Iterator[bool]:
        if size <= SMALL_BODY:
            yield True
            return
        with self._cond:
            free = self._cond.wait_for(lambda: self._bytes + size <= BODIES, BODY_WAIT)
            if free:
                self._bytes += size
        try:
            yield free
        finally:
            if free:
                with self._cond:
                    self._bytes -= size
                    self._cond.notify_all()


class _Server(LocalThreadingHTTPServer):
    """One thread for each connection, but never more than MAX_CONNECTIONS: past that a new one is closed at once."""

    def __init__(self, *args: Any, **kwargs: Any):
        self._places = threading.BoundedSemaphore(MAX_CONNECTIONS)
        super().__init__(*args, **kwargs)

    def process_request(self, request: Any, client_address: Any) -> None:
        if not self._places.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._places.release()
            raise

    def process_request_thread(self, request: Any, client_address: Any) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._places.release()

    def handle_error(self, request: Any, client_address: Any) -> None:
        error = sys.exc_info()[1]
        if not isinstance(error, OSError):  # a client that went away is nothing to write down
            print(f"a connection failed: {type(error).__name__}", file=sys.stderr, flush=True)


def _handler(api: AccountAPI, trust_proxy: bool) -> type[BaseHTTPRequestHandler]:
    crowd = _Crowd()

    class Handler(BaseHTTPRequestHandler):
        server_version = "ALICE"
        timeout = 60  # an answer nobody takes doesn't keep a thread
        room = crowd.body  # for a body that web.py reads whole
        sys_version = ""

        def setup(self) -> None:
            super().setup()
            self.rfile.close()
            self._timed = _Timed(self.connection, REQUEST_TIME, self.timeout)
            self.rfile = io.BufferedReader(self._timed)

        def _run(self) -> None:
            address = self.client_address[0]
            if trust_proxy and address in LOOPBACK:
                address = (self.headers.get("X-Forwarded-For") or address).split(",")[-1].strip()
            address = network(address)
            busy = Response(503, {"error": "The server is busy. Try again in a minute.", "code": "busy"})
            with crowd.place(address) as free:
                if not free:
                    self.close_connection = True
                    self._send(busy)
                    return
                # The apps' requests lie under /account as well; what a device signs is the part from /v1/ on. At the root
                # they stay for apps from before and for servers of people's own.
                if self.path.startswith("/account/v1/"):
                    self.path = self.path.removeprefix("/account")
                elif api.web is not None and api.web.mine(self.headers.get("Host"), self.path):
                    api.web.serve(self, address)  # nothing below answers there
                    return
                if self.command == "GET" and pages.serve(self, api, address):
                    return
                given = self.headers.get("Content-Length") or "0"
                length = int(given) if given.isascii() and given.isdigit() and len(given) < 12 else MAX_BODY + 1
                headers = {k.lower(): v for k, v in self.headers.items()}
                try:
                    if self.headers.get("Transfer-Encoding"):
                        raise _Fail(413, "The request is too large.")
                    api.check_size(headers, length)
                except _Fail as e:
                    self.close_connection = True
                    if e.status == 401:  # the app signs in again and sends it once more: let it finish sending first
                        self._timed.more(length)
                        while length > 0 and (part := self.rfile.read(min(length, SMALL_BODY))):
                            length -= len(part)
                    self._send(_refused(e.status, e))
                    return
                with crowd.body(length) as free:
                    if not free:
                        self.close_connection = True
                        self._send(busy)
                        return
                    self._timed.more(length)
                    body = self.rfile.read(length) if length else b""
                    if len(body) < length:
                        self.close_connection = True
                        return
                    answer = api.handle(self.command, self.path, headers, body, address)
                    del body
                self._send(answer)

        def _send(self, response: Response) -> None:
            if self.path.startswith("/v1/app/"):
                from alice.account.cloud_app import write_response

                write_response(self, response)
                return
            data = json.dumps(response.body).encode()
            self.send_response(response.status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Strict-Transport-Security", "max-age=31536000")
            self.send_header("X-Content-Type-Options", "nosniff")
            for name, value in response.headers:
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(data)

        do_GET = do_POST = _run

        def log_message(self, format: str, *args: Any) -> None:  # never log paths with anything secret in them
            pass

    return Handler


def make_server(api: AccountAPI, host: str = "127.0.0.1", port: int = 8445, cert: str = "", key: str = "",
                trust_proxy: bool = False) -> LocalThreadingHTTPServer:
    """The HTTP server for api. Without a certificate it listens only on the loopback address, for a reverse proxy
    that adds TLS in front of it (then trust_proxy takes the client's address from X-Forwarded-For)."""
    if not cert and host not in LOOPBACK:
        raise ValueError("the account server only listens beyond this machine with TLS (give a certificate)")
    server = _Server((host, port), _handler(api, trust_proxy))
    if cert:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(cert, key or None)
        server.socket = context.wrap_socket(server.socket, server_side=True,
                                            do_handshake_on_connect=False)  # in the connection's own thread
    return server
