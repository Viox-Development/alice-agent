"""A device's side of the ALICE account (#1054): sign-up, sign-in, approving devices and the two vaults.

AccountClient talks to the account server (alice.account.api) for one device. Every call is signed with the
device's own keys, so the tokens it keeps are of no use on another machine; they are still kept sealed to the
device's key in ALICE_HOME/account/session.json, which holds nothing else secret.

The vault keys never leave the device unwrapped. They are fetched wrapped for this device, opened in memory and
used to seal and open items here, so the server only ever stores ciphertext (and, for the cloud vault, holds its own
wrapped copy of the key, as the user chose).

Three checks keep a dishonest server or a copied session from getting in:
* the server's keys are pinned at the first contact, and a server that later shows other keys is refused;
* approving a new device needs its approval code and its fingerprint, which the user reads on the new device's own
  screen, so the server can't slip other keys in under the name of the device being approved;
* every vault key comes with the signature of the approved device that wrapped it, and a generation this device has
  seen keeps its key, so the server can't hand out a vault key of its own and read what is sealed with it. A key that
  came to a device without a signature (from an ALICE or a server before there were any) is not taken: share_keys(),
  run by every device that can open its keys, sends each device its keys once more, signed;
* after a device was removed this device writes nothing under a key the removed one had, whatever the server says about
  the rotation (_owed).

Signing in goes through the server's page in the browser (begin_link, finish_link; alice/account/link.py)."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import threading
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

from alice.account import api, crypto, store, vault
from alice.account import devicelog as dl
from alice.account import envelope as ev
from alice.config import alice_home
from alice.keyfile import hide

# The server every ALICE uses unless its owner names another one (Settings, under "Your own server"). Requests go to
# <address>/v1/..., and what a device signs starts at /v1: the path before it is only where the server is found. The
# Android app has the same address (AccountClient.java); tests/test_account_panel.py keeps the two together.
DEFAULT_SERVER = "https://alicelabs.app/account"
# What DEFAULT_SERVER was before: the same server, so whoever signed in there is signed in at DEFAULT_SERVER (today()).
FORMER_SERVERS: tuple[str, ...] = ("https://account.alicelabs.app", "https://204-216-213-242.sslip.io")
SESSION_VERSION = 1
TIMEOUT = 30
POLL_WAIT = 20  # seconds one gateway poll waits; under TIMEOUT
MAX_ANSWER = 4 * api.MAX_BODY  # an answer may be larger than a request: a whole vault comes back from /items
GET_BATCH = 2 * 1024 * 1024  # sealed bytes asked for in one /v1/vaults/get, well under the server's 3 MB
GET_NAMES = 64
ROTATE_AT_ONCE = 2 * 1024 * 1024  # sealed bytes of a vault that changes its key in one request
KEY_TTL = 60.0  # seconds the opened vault keys are reused before they are fetched again
LOOPBACK = api.LOOPBACK
APP_PREFIX = "/v1/app/api/v1/"  # the account's cloud chats (alice/account/cloud_app.py)
MAX_APP_ANSWER = 32 * 1024 * 1024  # a long cloud chat's history

Transport = Callable[[str, str, dict[str, str], bytes], tuple[int, dict[str, Any]]]


class AccountClientError(Exception):
    """A call the server refused, or a check here that failed. The message is fit to show the user."""

    def __init__(self, message: str, status: int = 0, recovery_code: str = "", code: str = ""):
        super().__init__(message)
        self.status = status
        self.code = code  # what kind of refusal, where the app does something about it ("confirm", "full", ...)
        self.recovery_code = recovery_code  # a new recovery code already in force when the call failed: show it


def _key_digest(key: vault.VaultKey) -> str:
    return hashlib.sha256(b"ALICE-account-v1 vault-key-pin\0" + key.key).hexdigest()


def _batches(sizes: dict[str, int]) -> list[list[str]]:
    """The items in lots of at most GET_NAMES and about GET_BATCH sealed bytes."""
    out: list[list[str]] = [[]]
    total = 0
    for name, size in sizes.items():
        if out[-1] and (len(out[-1]) >= GET_NAMES or total + size > GET_BATCH):
            out.append([])
            total = 0
        out[-1].append(name)
        total += size
    return [b for b in out if b]


def default_server() -> str:
    """DEFAULT_SERVER, or ALICE_ACCOUNT_SERVER for a test or a company's own."""
    return today(os.environ.get("ALICE_ACCOUNT_SERVER", "").strip().rstrip("/")) or DEFAULT_SERVER


def origin(url: str) -> str:
    """An address without its path: "https://alicelabs.app". The server's pages are named from there."""
    parts = urllib.parse.urlsplit(url)
    host = parts.netloc.lower()
    return f"{parts.scheme}://{host.removesuffix(':443') if parts.scheme == 'https' else host}"


def today(url: str) -> str:
    """The address a server has now: DEFAULT_SERVER for one of its former addresses and for anything else at its own name
    (one name has one account server), any other as it is."""
    try:
        known = origin(url) in {origin(u) for u in (DEFAULT_SERVER, *FORMER_SERVERS)}
    except ValueError:  # no address at all: check_url says so
        return url
    return DEFAULT_SERVER if known else url


def typed(text: str) -> str:
    """The server a person named by hand; "alice.example.com" alone is https."""
    text = text.strip()
    if re.fullmatch(r"[\w-]+(\.[\w-]+)+(:\d+)?(/\S*)?", text):
        text = "https://" + text
    return today(check_url(text))


def folder() -> Path:
    return alice_home() / "account"


def session_file() -> Path:
    return folder() / "session.json"


def fingerprint(keys: crypto.PublicKeys) -> str:
    """A device's keys as the user compares them on two screens: 16 letters in groups of four (80 bits)."""
    digest = hashlib.sha256(b"ALICE-account-v1 fingerprint\0" + keys.sign + keys.box).digest()[:10]
    text = base64.b32encode(digest).decode("ascii")
    return "-".join(text[i:i + 4] for i in range(0, len(text), 4))


def _same_fingerprint(a: str, b: str) -> bool:
    def norm(s: str) -> str:
        return "".join(c for c in s.upper() if c.isalnum())
    return norm(a) == norm(b)


def check_url(url: str) -> str:
    """The server's base URL, without a trailing slash. It must be https, except on this machine."""
    try:
        parts = urllib.parse.urlsplit(url.strip())
        host = parts.hostname or ""
    except ValueError:  # "https://["
        raise AccountClientError("The account server address must look like https://example.com.") from None
    if parts.scheme not in ("https", "http") or not host or parts.query or parts.fragment or parts.username:
        raise AccountClientError("The account server address must look like https://example.com.")
    if parts.scheme == "http" and host not in LOOPBACK:
        raise AccountClientError("The account server must use https (http only works on this machine).")
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path.rstrip("/"), "", ""))


def _opener() -> urllib.request.OpenerDirector:
    """HTTP(S) with certificate checks on and redirects refused (a redirect could carry the request, with its token,
    somewhere else)."""
    context = ssl.create_default_context()
    context.minimum_version = ssl.TLSVersion.TLSv1_2

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):  # noqa: ANN002, ANN003
            return None

    return urllib.request.build_opener(urllib.request.HTTPSHandler(context=context), NoRedirect)


def http_transport(base: str, timeout: float = TIMEOUT) -> Transport:
    """Calls over HTTP(S) through _opener()."""
    opener = _opener()

    def call(method: str, path: str, headers: dict[str, str], body: bytes) -> tuple[int, dict[str, Any]]:
        request = urllib.request.Request(base + path, data=body or None, method=method,
                                         headers={**headers, "Content-Type": "application/json"})
        try:
            with opener.open(request, timeout=timeout) as response:
                status, raw = response.status, response.read(MAX_ANSWER + 1)
        except urllib.error.HTTPError as e:
            status, raw = e.code, e.read(MAX_ANSWER + 1)
        except (urllib.error.URLError, OSError) as e:
            raise AccountClientError(f"Can't reach the account server: {getattr(e, 'reason', e)}") from None
        try:
            data = json.loads(raw) if raw else {}
        except ValueError:
            data = {}
        return status, data if isinstance(data, dict) else {}

    return call


class AccountClient:
    """One device's connection to its account. Keep one per process; it isn't meant to be shared between threads."""

    def __init__(self, url: str, keys: crypto.DeviceKeys, kind: str, name: str, *,
                 transport: Transport | None = None, clock: Callable[[], float] = time.time,
                 path: Path | None = None):
        if kind not in store.KINDS or kind == vault.SERVER_KIND:
            raise AccountClientError("Unknown device kind.")
        self.url = today(check_url(url))
        self.keys, self.kind, self.name = keys, kind, name
        self._call = transport or http_transport(self.url)
        self._clock = clock
        self._path = path or session_file()
        self.account = ""
        self.state = ""
        self._server: crypto.PublicKeys | None = None
        self._tokens: dict[str, Any] = {}
        self._registry: dict[str, ev.Sender] = {}
        self._registry_at = 0.0
        self._pin: tuple[int, str] | None = None  # (seq, head) of the device log this device last checked
        # {vault: (generation, SHA-256 of its key)} as this device opened them. None: a session from before the vault
        # keys were signed, whose keys are taken as they are once.
        self._vault_pins: dict[str, tuple[int, str]] | None = {}
        self._lock = threading.RLock()  # the PC's gateway bridge and its Account page share one client
        self._seen = ev.Seen()
        # {(vault, item): SHA-256 of the sealed bytes as last read}: what a conditional write expects (#1284)
        self.digests: dict[tuple[str, str], str] = {}
        self._held: tuple[float, dict[str, vault.VaultKey]] | None = None  # (when, keys) for put/get in a row
        # {vault: generation} a device this one removed could open: nothing is sealed under it any more (revoke, _pin_keys)
        self._owed: dict[str, int] = {}
        self._shared = ""  # the devices and key generations share_keys() last gave everybody their keys for
        self._info: dict[str, Any] = {}  # /v1/server as last read
        self._load()

    # ------------------------------------------------------------------------------------------------ session file
    def _load(self) -> None:
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(data, dict) or data.get("version") != SESSION_VERSION or today(str(data.get("url"))) != self.url \
                or data.get("device") != self.keys.device_id:
            return  # another server or another device's file: start clean rather than trust it
        saved = str(data["url"])
        try:
            self._server = crypto.PublicKeys.from_dict(data["server"]) if data.get("server") else None
            self.account = str(data.get("account") or "")
            self.state = str(data.get("state") or "")
            pin = data.get("log")
            if isinstance(pin, dict) and isinstance(pin.get("seq"), int) and isinstance(pin.get("head"), str):
                self._pin = (pin["seq"], pin["head"])
            pins = data.get("vaults")
            if isinstance(pins, dict):
                self._vault_pins = {str(n): (int(v[0]), str(v[1])) for n, v in pins.items()}
            else:
                self._vault_pins = None if self.account and self.state == "approved" else {}
            self._owed = {str(n): int(g) for n, g in (data.get("owed") or {}).items()}
            self._shared = str(data.get("shared") or "")
            sealed = data.get("tokens")
            if sealed:
                self._tokens = json.loads(self.keys.open(crypto.unb64(sealed), "account-session",
                                                         aad=self._session_aad(saved)))
        except (KeyError, ValueError, TypeError, crypto.CryptoError):
            self._tokens = {}
            return
        if saved != self.url:  # the server moved: kept under its new address from here on, with the keys it had
            self._save()

    def _session_aad(self, url: str = "") -> bytes:
        return f"{url or self.url}\0{self.keys.device_id}".encode()

    def _alone(self, seconds: float = 3.0) -> Any:
        """The app and the core write the same session file: one at a time."""
        from alice.filelock import file_lock

        self._path.parent.mkdir(parents=True, exist_ok=True)
        return file_lock(self._path.with_suffix(".lock"), seconds)

    def _save(self) -> None:
        with self._lock, self._alone():
            self._write()

    def _take_newer(self) -> bool:
        """Another process on this session file may have refreshed since it was read. Its tokens replace the ones held
        here: a used refresh token ends the sign-in at the server."""
        if not self._tokens.get("refresh"):
            return False
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
            if (data["device"], data["account"], today(str(data["url"]))) != (self.keys.device_id, self.account, self.url):
                return False
            saved = json.loads(self.keys.open(crypto.unb64(data["tokens"]), "account-session",
                                              aad=self._session_aad(str(data["url"]))))
            if saved["access_expires"] <= self._tokens.get("access_expires", 0):
                return False
        except (OSError, KeyError, ValueError, TypeError, AttributeError, crypto.CryptoError):
            return False
        self._tokens = saved
        return True

    def _write(self) -> None:
        self._take_newer()  # never put older tokens back over another process's newer ones
        data: dict[str, Any] = {"version": SESSION_VERSION, "url": self.url, "device": self.keys.device_id,
                                "account": self.account, "state": self.state,
                                "server": self._server.to_dict() if self._server else None, "tokens": None,
                                "log": {"seq": self._pin[0], "head": self._pin[1]} if self._pin else None}
        if self._vault_pins is not None:
            data["vaults"] = {n: list(p) for n, p in self._vault_pins.items()}
        if self._owed:
            data["owed"] = self._owed
        if self._shared:
            data["shared"] = self._shared
        if self._tokens:
            sealed = crypto.seal(self.keys.public, json.dumps(self._tokens).encode(), "account-session",
                                 aad=self._session_aad())
            data["tokens"] = crypto.b64(sealed)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            hide(tmp)
            json.dump(data, f, indent=1)
        os.replace(tmp, self._path)

    @property
    def signed_in(self) -> bool:
        return bool(self._tokens)

    # ------------------------------------------------------------------------------------------------------ calls
    def _request(self, method: str, path: str, data: dict[str, Any] | None = None, *, auth: bool = True,
                 sign: bool = True) -> dict[str, Any]:
        body = b"" if data is None else json.dumps(data).encode()
        for attempt in (1, 2):
            headers = api.sign_request(self.keys, method, path, body, now=self._clock()) if sign else {}
            access = ""
            if auth:
                access = str(self._tokens.get("access") or "")
                if not access:
                    raise AccountClientError("This device isn't signed in.")
                headers["Authorization"] = "Bearer " + access
            status, answer = self._call(method, path, headers, body)
            if status == 401 and auth and attempt == 1 and self._refresh(access):
                continue
            if status != 200:
                message = answer.get("error") if isinstance(answer.get("error"), str) else ""
                if not message and status != 401:  # the account server always says why: something else answered for it
                    raise AccountClientError(f"Can't reach the account server: it answered {status}.")
                raise AccountClientError(message or f"The account server answered {status}.", status,
                                         code=str(answer.get("code") or ""))
            return answer
        raise AccountClientError("This device's sign-in ended; sign in again.", 401)

    def _refresh(self, stale: str = "") -> bool:
        """New tokens with the refresh token. A refresh token works once, so two threads must never both use it:
        the second one finds the access token already changed and just tries again."""
        with self._lock, self._alone(10.0):  # so does another process: it would use the same token up
            if stale and self._tokens.get("access") and self._tokens["access"] != stale:
                return True
            return self._refresh_now()

    def _refresh_now(self) -> bool:
        if self._take_newer() and self._tokens.get("access_expires", 0) > self._clock():
            return True
        token = self._tokens.get("refresh")
        if not token:
            return False
        proof = self.keys.sign("token-refresh", store.AccountStore.refresh_message(token))
        body = json.dumps({"refresh": token, "device": self.keys.device_id, "proof": crypto.b64(proof)}).encode()
        status, answer = self._call("POST", "/v1/refresh", {}, body)
        if status in (400, 401, 403) and answer.get("error"):  # the server's own no: this sign-in is over
            if self._take_newer():  # unless another process refreshed meanwhile
                return True
            self._tokens = {}
            self._write()
            return False
        if status != 200 or not isinstance(answer.get("tokens"), dict):  # it is restarting or busy: signed in all the same
            raise AccountClientError(f"Can't reach the account server: it answered {status}.")
        self._tokens = answer["tokens"]
        self._write()
        return True

    # ---------------------------------------------------------------------------------------- the cloud chats
    def app_open(self, method: str, rest: str, data: dict[str, Any] | None = None, *,
                 timeout: float = TIMEOUT) -> Any:
        """A signed request to the account's cloud chat API (/v1/app/api/v1/<rest>, alice/account/cloud_app.py), for
        the desktop's cloud chats (#1050 step 11). The answer is the open HTTP response, any status, to read and close:
        the event stream is read line by line while it lasts. Signed and refreshed once on a 401 like _request."""
        if not rest or rest.startswith("/") or ".." in rest or "#" in rest:
            raise AccountClientError("Not a cloud chat request.")
        path = APP_PREFIX + rest
        body = b"" if data is None else json.dumps(data).encode()
        opener = self._app_opener()
        for attempt in (1, 2):
            access = str(self._tokens.get("access") or "")
            if not access:
                raise AccountClientError("This device isn't signed in.", 401)
            headers = {**api.sign_request(self.keys, method, path, body, now=self._clock()),
                       "Authorization": "Bearer " + access}
            if body:
                headers["Content-Type"] = "application/json"
            request = urllib.request.Request(self.url + path, data=body or None, method=method, headers=headers)
            try:
                response = opener.open(request, timeout=timeout)
            except urllib.error.HTTPError as e:
                response = e  # a response like any other: its status, headers and body
            except (urllib.error.URLError, OSError) as e:
                raise AccountClientError(f"Can't reach the account server: {getattr(e, 'reason', e)}") from None
            if response.status == 401 and attempt == 1:
                response.close()
                if self._refresh(access):
                    continue
                raise AccountClientError("This device's sign-in ended; sign in again.", 401)
            return response
        raise AccountClientError("This device's sign-in ended; sign in again.", 401)

    def app(self, method: str, rest: str, data: dict[str, Any] | None = None) -> tuple[int, Any]:
        """One cloud chat call: (status, the JSON answer: a dict, a list, or None when it isn't JSON)."""
        response = self.app_open(method, rest, data)
        try:
            status, raw = response.status, response.read(MAX_APP_ANSWER + 1)
        except OSError as e:
            raise AccountClientError(f"Can't reach the account server: {e}") from None
        finally:
            response.close()
        if len(raw) > MAX_APP_ANSWER:
            raise AccountClientError("The account server's answer is too large.")
        try:
            return status, json.loads(raw) if raw else None
        except ValueError:
            return status, None

    _opener_cache: urllib.request.OpenerDirector | None = None

    def _app_opener(self) -> urllib.request.OpenerDirector:
        if self._opener_cache is None:
            self._opener_cache = _opener()
        return self._opener_cache

    def _device_fields(self) -> dict[str, Any]:
        return {"device": self.keys.public.to_dict(), "device_name": self.name, "kind": self.kind}

    # ------------------------------------------------------------------------------------------------- the server
    def server_keys(self) -> crypto.PublicKeys:
        """The server's keys, pinned the first time: a server that later shows other keys is refused."""
        answer = self._info = self._request("GET", "/v1/server", auth=False, sign=False)
        try:
            keys = crypto.PublicKeys.from_dict(answer["keys"])
        except (KeyError, TypeError, ValueError):
            raise AccountClientError("The account server sent no usable keys.") from None
        if self._server is None:
            self._server = keys
            if self.account:  # a server that is only being tried must not take the place of the saved sign-in
                self._save()
        elif keys != self._server:
            raise AccountClientError("The account server's keys changed since this device first met it. Don't sign in "
                                     "until you know why (a new server needs this device to forget the old one).")
        return keys

    def new_totp(self) -> tuple[bytes, str]:
        """A new TOTP secret for sign-up: (secret, the text to type into an authenticator app)."""
        answer = self._request("POST", "/v1/totp", auth=False, sign=False)
        return crypto.unb64(answer["secret"]), str(answer["text"])

    # ---------------------------------------------------------------------------------------- sign-up and sign-in
    def sign_up(self, name: str, password: str, totp_secret: bytes, totp_code: str, invite: str = "") -> str:
        """Make the account with this device as its first device, and both vaults. Returns the recovery code, which
        the user must write down: it is the only way back into the vaults if every device is lost. invite: what the
        server's owner made with `alice server invite`; without one, accounts are made on the sign-in page."""
        server = self.server_keys()
        answer = self._request("POST", "/v1/signup", {
            "name": name, "password": password, "totp_secret": crypto.b64(totp_secret), "totp_code": totp_code,
            **({"invite": invite} if invite else {}), **self._device_fields()}, auth=False)
        self._enter(answer["account"], "approved", answer["tokens"])
        return self._set_up(server)

    def _enter(self, account: str, state: str, tokens: dict[str, Any]) -> None:
        if account != self.account:  # another account: its log and vault keys are checked afresh
            self._pin, self._vault_pins, self._registry, self._owed, self._shared = None, {}, {}, {}, ""
        self.account, self.state, self._tokens = account, state, tokens
        self._held = None
        self._save()

    def set_up(self) -> str:
        """Finish a new account on its first device: the device log and the vaults. Returns the recovery code, or ""
        when the vaults are there already. It goes on where an earlier try stopped."""
        if self.state != "approved" or self._request("GET", "/v1/vaults")["vaults"]:
            return ""
        return self._set_up(self.server_keys())

    def _set_up(self, server: crypto.PublicKeys) -> str:
        if not self._request("GET", "/v1/log")["log"]:
            root = dl.root(self.account, self.keys, self.kind, now=self._clock())
            self._request("POST", "/v1/log/start", {"record": root})
        keys = {n: vault.new_key(n) for n in vault.VAULTS}
        recovery = crypto.new_key()
        record = self._entry("recovery", keys=crypto.recovery_signer(recovery).public)
        wrapped: dict[str, dict[str, str]] = {}
        proofs: dict[str, dict[str, str]] = {}
        for n, k in keys.items():
            holders = {self.keys.device_id: (self.keys.public, self.kind), store.SERVER: (server, vault.SERVER_KIND)}
            wrapped[n], proofs[n] = self._wrap(k, holders)
        self._request("POST", "/v1/vaults/create", {
            "keys": wrapped, "proofs": proofs, "recovery": {n: crypto.b64(vault.recovery_wrap(k, self.account, recovery))
                                          for n, k in keys.items()},
            "verifier": crypto.b64(vault.recovery_verifier(recovery)), "record": record})
        self._pin_keys(keys)
        return crypto.recovery_code(recovery)

    def _wrap(self, key: vault.VaultKey,
              holders: dict[str, tuple[crypto.PublicKeys, str]]) -> tuple[dict[str, str], dict[str, str]]:
        """key wrapped for each holder that may have it, and this device's signature over each ("vault-wrap")."""
        wrapped, proofs = {}, {}
        for holder, (public, kind) in holders.items():
            if vault.may_hold(key.vault, kind):
                blob = vault.wrap_for(key, self.account, public, kind)
                message = vault.wrap_message(self.account, key.vault, key.generation, holder, blob)
                wrapped[holder], proofs[holder] = crypto.b64(blob), crypto.b64(self.keys.sign("vault-wrap", message))
        return wrapped, proofs

    def _pin_keys(self, keys: dict[str, vault.VaultKey]) -> None:
        pins = dict(self._vault_pins or {})
        pins.update({n: (k.generation, _key_digest(k)) for n, k in keys.items()})
        owed = {n: g for n, g in self._owed.items() if n not in keys or keys[n].generation <= g}
        if pins != self._vault_pins or owed != self._owed:
            self._vault_pins, self._owed = pins, owed
            self._save()

    # Signing in on the server's page in the browser (alice/account/link.py) --------------------------------------
    def server_info(self) -> dict[str, Any]:
        """What the server is and offers (its release, ways to sign in, whether it takes new accounts), its keys
        checked like server_keys()."""
        self.server_keys()
        return self._info

    def begin_link(self, back: str | int = "", mode: str = "signin") -> dict[str, Any]:
        """Start a sign-in in the browser. back: the loopback port of this app that the page comes back to, or "app".
        mode: "signin", "confirm" (prove once more who the user is) or "add" (another way to sign in). Returns {"link",
        "url", "ends", ...}: open url in the browser."""
        self.server_keys()
        try:
            answer = self._request("POST", "/v1/link/begin", {"mode": mode, "back": back, **self._device_fields()},
                                   auth=mode != "signin")
        except AccountClientError as e:
            if e.status == 404:
                raise AccountClientError("This server is too old for signing in through the browser.", 404, code="old") \
                    from None
            raise
        link, path = str(answer.get("link")), str(answer.get("path"))
        if not re.fullmatch(r"[A-Za-z0-9_-]{8,64}", link) or not re.fullmatch(r"(/[a-z]{1,40}){1,4}", path):
            raise AccountClientError("The account server answered something unexpected.")
        return {**answer, "url": f"{origin(self.url)}{path}#{link}"}  # path counts from the server's name, not from self.url

    def link_state(self, link: str) -> str:
        """"waiting", "opened" or "done"."""
        return str(self._request("POST", "/v1/link/state", {"link": link, **self._device_fields()}, auth=False)["state"])

    def finish_link(self, link: str, code: str) -> dict[str, Any]:
        """The page came back with its code (or the user typed it): sign in. {"state", "new"} or {"added": way}."""
        answer = self._request("POST", "/v1/link/finish", {"link": link, "code": code, **self._device_fields()},
                               auth=False)
        if "added" in answer:
            return {"added": str(answer["added"])}
        self._enter(answer["account"], answer["device"]["state"], answer["tokens"])
        return {"state": self.state, "new": bool(answer.get("new"))}

    # The account -------------------------------------------------------------------------------------------------
    def account_info(self) -> dict[str, Any]:
        """The account as its owner sees it: ways to sign in, space used, a start-over that was asked for."""
        return self._request("GET", "/v1/account")

    def remove_way(self, kind: str, way_id: str = "") -> dict[str, Any]:
        return self._request("POST", "/v1/account/ways/remove", {"kind": kind, "id": way_id})["ways"]

    def web_access(self, on: bool) -> None:
        """Let browsers sign in to this account, or not (which signs them out)."""
        self._request("POST", "/v1/account/web", {"on": on})

    def report(self, reason: str, note: str, answer: str) -> None:
        """An answer the person reported; a server from before the route says 404."""
        self._request("POST", "/v1/report", {"reason": reason, "note": note, "answer": answer})

    def delete_account(self) -> None:
        """Delete the account with everything it keeps on the server, for good."""
        self._request("POST", "/v1/account/delete", {"sure": True})
        self._tokens, self._held, self.state = {}, None, ""
        self._enter("", "", {})

    def ask_reset(self) -> float:
        """Every device and the recovery code are lost: ask to start over. Returns when it may be done."""
        return float(self._request("POST", "/v1/account/reset", {"action": "ask"})["at"])

    def stop_reset(self) -> None:
        self._request("POST", "/v1/account/reset", {"action": "stop"})

    def start_over(self) -> str:
        """Empty the account, once the wait is over, and set it up again. Returns the new recovery code."""
        self._request("POST", "/v1/account/reset", {"action": "start"})
        self._pin, self._vault_pins, self._registry, self._held = None, {}, {}, None
        self._owed, self._shared = {}, ""
        self.state = "approved"
        self._save()
        return self.set_up()

    # Adding a device with a QR code ------------------------------------------------------------------------------
    def invite(self) -> dict[str, Any]:
        """On an approved device: {"text": what its QR code says, "key", "ends"}. The key is made here and only shown
        on the screen: what the new device seals with it, the server can neither read nor forge. r is the hash of the
        account's first log entry, so the new device can tell a server that would put it in another account."""
        root = bytes.fromhex(self.log_state().root)
        answer = self._request("POST", "/v1/devices/invite", {})
        key = crypto.new_key()
        text = "alice://join?" + urllib.parse.urlencode({"s": self.url, "i": answer["invite"], "k": crypto.b64(key),
                                                          "r": crypto.b64(root)})
        return {"text": text, "key": key, "ends": float(answer["ends"])}

    def join(self, text: str) -> str:
        """On a new device: sign in with another device's QR code. Returns the state; "pending" until the owner says
        yes on that device."""
        parts = urllib.parse.urlsplit(text)
        fields = dict(urllib.parse.parse_qsl(parts.query, max_num_fields=8))
        try:
            key, invite, root = crypto.unb64(fields["k"]), fields["i"], crypto.unb64(fields["r"]).hex()
        except (KeyError, ValueError):
            raise AccountClientError("That isn't a code from ALICE.") from None
        if parts.scheme != "alice" or parts.netloc != "join" or today(check_url(fields.get("s", ""))) != self.url:
            raise AccountClientError("That isn't a code from ALICE.")
        self.server_keys()
        answer = self._request("POST", "/v1/devices/join", {"invite": invite, **self._device_fields()}, auth=False)
        self._enter(answer["account"], answer["device"]["state"], answer["tokens"])
        if self.log_state().root != root:
            try:
                self.sign_out()
            except AccountClientError:
                pass  # signed out here either way; the refusal below says why
            raise AccountClientError("The server showed another account than the code did. Don't trust this server.")
        if answer.get("code"):
            note = json.dumps({"code": answer["code"], "fingerprint": fingerprint(self.keys.public)}).encode()
            sealed = crypto.encrypt(key, note, "device-join", aad=self.keys.device_id.encode())
            self._request("POST", "/v1/devices/note", {"note": crypto.b64(sealed)})
        return self.state

    def joined(self, key: bytes, since: float = 0.0) -> dict[str, Any] | None:
        """On the inviting device: the pending device that scanned the code, checked against the keys the server lists
        for it: {"id", "name", "kind", "code", "fingerprint"}, ready for approve(). None while there is none. since:
        when the code was shown (the server's clock): a device the account knows already comes back in without asking,
        and is then named with "known": True and no code."""
        devices = self._request("GET", "/v1/devices")["devices"]
        for d in devices:
            if d.get("state") != "pending" or not d.get("note"):
                continue
            try:
                note = json.loads(crypto.decrypt(key, crypto.unb64(d["note"]), "device-join", aad=str(d["id"]).encode()))
                keys = crypto.PublicKeys.from_dict(d["keys"])
            except (crypto.CryptoError, ValueError, KeyError, TypeError):
                continue  # another invitation's
            if keys.device_id == d["id"] and _same_fingerprint(fingerprint(keys), str(note.get("fingerprint"))):
                return {"id": d["id"], "name": str(d.get("name") or ""), "kind": d["kind"], "code": str(note["code"]),
                        "fingerprint": fingerprint(keys)}
        if since:
            back = {str(x.get("device")) for x in self.sign_ins()
                    if x.get("method") == "invited" and x.get("ok") and float(x.get("at") or 0) >= since}
            for d in devices:
                if d["id"] in back and d.get("state") == "approved":
                    return {"id": d["id"], "name": str(d.get("name") or ""), "kind": d["kind"], "known": True}
        return None

    def approval_text(self) -> dict[str, str]:
        """On a pending device: its approval code and fingerprint, and both as the text of a QR code that an approved
        phone reads."""
        code, shown = self.approval_code()
        text = "alice://approve?" + urllib.parse.urlencode({"d": self.keys.device_id, "c": code, "f": shown})
        return {"code": code, "fingerprint": shown, "text": text}

    def sign_in(self, name: str, password: str, totp_code: str) -> str:
        """Sign this device in. Returns its state: "approved", or "pending" for a new device, which then needs
        another device's approval (approval_code) or the recovery code (recover) before it can open the vaults."""
        self.server_keys()
        answer = self._request("POST", "/v1/signin", {"name": name, "password": password, "totp_code": totp_code,
                                                      **self._device_fields()}, auth=False)
        self._enter(answer["account"], answer["device"]["state"], answer["tokens"])
        return self.state

    def sign_out(self) -> None:
        """End this device's sign-in here and on the server. The device stays in the account's list until revoked."""
        try:
            if self._tokens:
                self._request("POST", "/v1/signout", {})
        finally:
            self._tokens = {}
            self._held = None
            self._save()

    # ---------------------------------------------------------------------------------------------------- devices
    def devices(self) -> list[dict[str, Any]]:
        """The account's devices, each with its fingerprint added."""
        listed = self._request("GET", "/v1/devices")["devices"]
        approved = self.log_state().approved
        for d in listed:
            d["fingerprint"] = fingerprint(crypto.PublicKeys.from_dict(d["keys"]))
            if d["state"] == "approved" and d["id"] not in approved:
                d["state"] = "unverified"  # the server says approved, the signed log doesn't: never trust it
        return listed

    def refresh_state(self) -> str:
        """Ask the server for this device's state, for a pending device waiting to be approved elsewhere."""
        mine = next((d for d in self._request("GET", "/v1/devices")["devices"] if d["id"] == self.keys.device_id), None)
        if mine is None:
            raise AccountClientError("This device was removed from the account.")
        if mine["state"] != self.state:
            self.state = mine["state"]
            self._save()
        return self.state

    def sign_ins(self) -> list[dict[str, Any]]:
        return self._request("GET", "/v1/signins")["signins"]

    def passkeys(self) -> list[dict[str, Any]] | None:
        """The account's passkeys on this server (id, created, last_used, transports, synced), or None when the server
        has passkeys off or isn't reached by its public name. Adding one needs a browser: begin_link(mode="add")."""
        try:
            return self._request("GET", "/v1/passkeys")["passkeys"]
        except AccountClientError as e:
            if e.status in (403, 404) and self.state == "approved":
                return None
            raise

    def remove_passkey(self, passkey_id: str) -> None:
        self._request("POST", "/v1/passkeys/remove", {"id": passkey_id})

    def approval_code(self) -> tuple[str, str]:
        """On a new (pending) device: (the code, this device's fingerprint), both to show on its screen."""
        return self._request("POST", "/v1/devices/code", {})["code"], fingerprint(self.keys.public)

    def approve(self, device_id: str, code: str, shown_fingerprint: str) -> dict[str, Any]:
        """On an approved device: approve a pending one with the code and the fingerprint the user reads on its
        screen, then give it the vault keys. The fingerprint is checked here against the keys the server lists, so a
        server can't approve other keys than the ones on the user's new device."""
        listed = {d["id"]: d for d in self.devices()}
        new = listed.get(device_id)
        if new is None or new["state"] != "pending":
            raise AccountClientError("That device isn't waiting for approval.")
        if not _same_fingerprint(new["fingerprint"], shown_fingerprint):
            raise AccountClientError("The fingerprint doesn't match the device's keys. Don't approve it.")
        keys = crypto.PublicKeys.from_dict(new["keys"])
        if keys.device_id != device_id:
            raise AccountClientError("The server listed keys that don't belong to that device. Don't approve it.")
        held = self._vault_keys()  # first: a device let in by one that can't open the vaults would stay outside for good
        record = self._entry("add", device_id, keys, new["kind"])
        approved = self._request("POST", "/v1/devices/approve", {"device": device_id, "code": code,
                                                                 "record": record})["device"]
        self._give_keys(device_id, keys, new["kind"], held)
        try:
            self.share_keys()
        except AccountClientError:
            pass  # the PC's sync does it again
        return approved

    def _give_keys(self, device_id: str, keys: crypto.PublicKeys, kind: str,
                   held: dict[str, vault.VaultKey]) -> None:
        wrapped, proofs = {}, {}
        for n, k in held.items():
            if vault.may_hold(n, kind):
                blobs, signed = self._wrap(k, {device_id: (keys, kind)})
                wrapped[n], proofs[n] = blobs[device_id], signed[device_id]
        if wrapped:
            self._request("POST", "/v1/vaults/keys", {"device": device_id, "keys": wrapped, "proofs": proofs})

    def share_keys(self) -> int:
        """Give every approved device of the signed log its vault keys, signed by this one: a device that was let in, or
        whose vaults moved to new keys, while an ALICE or a server from before the signatures was involved holds keys it
        won't take. Done once for each set of devices and keys; returns how many devices got theirs. Nothing on a server
        that wouldn't keep the signatures."""
        if self.state != "approved":
            return 0
        held = self._vault_keys()
        log = self.log_state()
        about = hashlib.sha256(json.dumps([log.head, sorted((n, k.generation) for n, k in held.items())])
                               .encode()).hexdigest()
        if about == self._shared or not self.server_info().get("link"):
            return 0
        given = 0
        for device, (keys, kind) in log.approved.items():
            try:
                self._give_keys(device, keys, kind, held)
                given += 1
            except AccountClientError as e:
                if e.status != 400:  # 400: a device the server lets go of just now; the others still get theirs
                    raise
        self._shared = about
        self._save()
        return given

    def recover(self, recovery_code: str) -> None:
        """On a pending device, with no other device to approve it: the recovery code approves it and gives it the
        vault keys."""
        try:
            recovery = crypto.parse_recovery_code(recovery_code)
        except ValueError:
            raise AccountClientError("That isn't a recovery code (check the letters).") from None
        try:
            record = dl.make(self.log_state(), crypto.recovery_signer(recovery), dl.RECOVERY, "add",
                             self.keys.device_id, self.keys.public, self.kind, now=self._clock())
        except dl.LogError:
            raise AccountClientError("The recovery code doesn't belong to this account.") from None
        answer = self._request("POST", "/v1/recovery", {"verifier": crypto.b64(vault.recovery_verifier(recovery)),
                                                        "record": record})
        held = {}
        for n, v in answer["vaults"].items():
            try:
                held[n] = vault.recovery_unwrap(recovery, self.account, n, int(v["generation"]),
                                                crypto.unb64(v["recovery"]))
            except vault.VaultError:
                raise AccountClientError("The recovery code doesn't open the vaults.") from None
        self.state = "approved"
        self._save()
        self._pin_keys(held)  # the recovery key opened them: only the owner's devices could have wrapped them with it
        self._give_keys(self.keys.device_id, self.keys.public, self.kind, held)

    def revoke(self, device_id: str, recovery_code: str = "") -> str:
        """Remove a device. If it could open a vault, every such vault moves to a new key at once so the removed
        device can't read anything written from now on. The new keys are wrapped for recovery with recovery_code
        when it is given; otherwise a new recovery key is made and its code returned, and the old one stops
        working. Returns "" when the old recovery code still holds. Called again for a device that is out already, it
        finishes what stopped halfway."""
        if device_id == self.keys.device_id:
            raise AccountClientError("Remove this device from another device, or sign out here.")
        log = self.log_state()
        held = self._vault_keys()  # first: a device that can't open the vaults can't move them to new keys either
        if device_id not in log.revoked:
            record = self._entry("revoke", device_id) if device_id in log.approved else None
            self._request("POST", "/v1/devices/revoke", {"device": device_id, "record": record})
            if record is not None:
                # from here on the server's word isn't needed for what has to change: it could hide it
                kind = log.approved[device_id][1]
                with self._lock:
                    self._owed.update({n: k.generation for n, k in held.items() if vault.may_hold(n, kind)})
                    self._save()
        return self.rotate(recovery_code)

    def rotation_due(self, state: dict[str, Any] | None = None) -> list[str]:
        """The vaults that must move to a new key because a device was removed: as the server says, and as this device
        knows itself."""
        if state is None:
            state = self._request("GET", "/v1/vaults")["vaults"]
        return [n for n, v in state.items() if n in vault.VAULTS
                and (v.get("rotate") or int(v["generation"]) <= self._owed.get(n, 0))]

    def rotate(self, recovery_code: str = "") -> str:
        """Move every vault that must rotate to its next key (see revoke)."""
        state = self._request("GET", "/v1/vaults")["vaults"]
        due = self.rotation_due(state)
        if not due:
            return ""
        if recovery_code:
            try:
                recovery, new_code = crypto.parse_recovery_code(recovery_code), ""
            except ValueError:
                raise AccountClientError("That isn't a recovery code (check the letters).") from None
            now = self.log_state().recovery
            if now is not None and now.to_dict() != crypto.recovery_signer(recovery).public.to_dict():
                raise AccountClientError("The recovery code doesn't belong to this account.")  # an older one: with it no code would open the vaults
        else:
            recovery = crypto.new_key()
            new_code = crypto.recovery_code(recovery)
        held = self._vault_keys(state)
        due = [n for n in due if n in held]
        devices = [{"id": i, "keys": k.to_dict(), "kind": kind} for i, (k, kind) in self.log_state().approved.items()]
        server = self.server_keys()
        if new_code:  # the new recovery key goes in first, so no vault is ever left under a key the user hasn't seen
            self._replace_recovery(held, recovery)
        try:
            self._rotate(due, held, devices, server, recovery)
            now = self._request("GET", "/v1/vaults")["vaults"]
            if any(int(now.get(n, {}).get("generation") or 0) < held[n].generation for n in due):
                raise AccountClientError("The server didn't change the vault keys after a device was removed. Don't trust "
                                         "this server.")
            self._pin_keys({n: held[n] for n in due})
        except AccountClientError as e:
            raise AccountClientError(str(e), e.status, new_code, e.code) from None
        finally:
            self._held = None  # read on the way: the keys from before
        return new_code

    def _rotate(self, due: list[str], held: dict[str, vault.VaultKey], devices: list[dict[str, Any]],
                server: crypto.PublicKeys, recovery: bytes) -> None:
        for n in due:
            old = held[n]
            new = vault.next_key(old)
            holders = {d["id"]: (crypto.PublicKeys.from_dict(d["keys"]), d["kind"]) for d in devices}
            keys, proofs = self._wrap(new, {**holders, store.SERVER: (server, vault.SERVER_KIND)})
            step = {"vault": n, "generation": new.generation, "keys": keys, "proofs": proofs,
                    "recovery": crypto.b64(vault.recovery_wrap(new, self.account, recovery))}
            sizes = {k: v["size"] for k, v in self.list_items(n).items()}
            if sum(sizes.values()) <= ROTATE_AT_ONCE or not self._staging():
                items = {k: crypto.unb64(v) for k, v in self._request("POST", "/v1/vaults/items",
                                                                       {"vault": n})["items"].items()}
                resealed = vault.reseal(old, new, self.account, items)
                self._request("POST", "/v1/vaults/rotate", {**step, "items": {k: crypto.b64(v) for k, v in
                                                                              resealed.items()}})
            else:
                self._stage(old, new, sizes)
                self._request("POST", "/v1/vaults/rotate", {**step, "staged": True})
            held[n] = new

    def _staging(self) -> bool:
        """Does the server take a big vault's new items a few at a time? One from before takes them all at once or not
        at all."""
        return bool(self._info.get("link"))

    def _stage(self, old: vault.VaultKey, new: vault.VaultKey, sizes: dict[str, int]) -> None:
        """Seal a big vault's items again, a few megabytes at a time; rotate(staged) then swaps them in at once."""
        for names in _batches(sizes):
            got = {k: crypto.unb64(v) for k, v in self._request(
                "POST", "/v1/vaults/get", {"vault": old.vault, "names": names})["items"].items()}
            again = vault.reseal(old, new, self.account, got)
            self._request("POST", "/v1/vaults/rotate/items", {
                "vault": old.vault, "generation": new.generation,
                "items": {k: {"data": crypto.b64(v), "base": crypto.b64(hashlib.sha256(got[k]).digest())}
                          for k, v in again.items()}})

    def _replace_recovery(self, held: dict[str, vault.VaultKey], recovery: bytes) -> None:
        self._request("POST", "/v1/recovery/replace", {
            "recovery": {n: crypto.b64(vault.recovery_wrap(k, self.account, recovery)) for n, k in held.items()},
            "verifier": crypto.b64(vault.recovery_verifier(recovery)),
            "record": self._entry("recovery", keys=crypto.recovery_signer(recovery).public)})

    def new_recovery_code(self) -> str:
        """Replace the recovery key (for example after the old code was seen by someone else)."""
        recovery = crypto.new_key()
        self._replace_recovery(self._vault_keys(), recovery)
        return crypto.recovery_code(recovery)

    # ----------------------------------------------------------------------------------------------------- vaults
    def _checked_key(self, name: str, v: dict[str, Any]) -> vault.VaultKey:
        """This device's key of a vault, once it is sure where it came from: the same key as before for a generation
        this device has seen, or a new one signed by an approved device of the account's signed log."""
        generation, wrapped = int(v["generation"]), crypto.unb64(v["key"])
        key = vault.unwrap(self.keys, self.account, name, generation, wrapped)
        pinned = (self._vault_pins or {}).get(name)
        if pinned is not None and generation == pinned[0]:
            if _key_digest(key) != pinned[1]:
                raise AccountClientError("The server sent another key for a vault than before. Did somebody start the account over? Then remove "
                                         "this device on another one and sign in here again. If nobody did, don't trust this server.")
            return key
        if pinned is not None and generation < pinned[0]:
            raise AccountClientError("The server went back to an old vault key. Don't trust this server.")
        if self._vault_pins is not None:  # None: a session from before the signatures, taken as it is this once
            by = self.log_state().approved.get(str(v.get("by") or ""))
            try:
                if by is None or not v.get("proof"):
                    raise crypto.CryptoError("unsigned")
                crypto.verify(by[0], "vault-wrap",
                              vault.wrap_message(self.account, name, generation, self.keys.device_id, wrapped),
                              crypto.unb64(v["proof"]))
            except (crypto.CryptoError, ValueError):
                if not v.get("proof") and not self.server_info().get("link"):
                    raise AccountClientError("This server is older than your ALICE, so this device can't open the account "
                                             "yet. It can once the server is updated.", code="old") from None
                raise AccountClientError("A vault key isn't signed by one of your devices. Update ALICE on your other "
                                         "devices, then try again.") from None
            self._pin_keys({name: key})
        return key

    def _vault_keys(self, state: dict[str, Any] | None = None) -> dict[str, vault.VaultKey]:
        if state is None:
            state = self._request("GET", "/v1/vaults")["vaults"]
        held = {}
        for n, v in (state or {}).items():
            if n in vault.VAULTS and v.get("key"):
                held[n] = self._checked_key(n, v)
        if not held:
            raise AccountClientError("This device can't open the vaults yet; approve it from another device first.")
        if self._vault_pins is None:
            self._pin_keys(held)
        self._held = (self._clock(), held)
        return held

    def _key(self, name: str, fresh: bool = False) -> vault.VaultKey:
        """The vault's key; the one opened in the last KEY_TTL seconds is reused, so syncing many items doesn't ask
        the server for the keys before each one."""
        if name not in vault.VAULTS:
            raise AccountClientError(f"Unknown vault {name!r}.")
        cached = self._held
        if not fresh and cached is not None and 0 <= self._clock() - cached[0] < KEY_TTL and name in cached[1]:
            return cached[1][name]
        key = self._vault_keys().get(name)
        if key is None:
            raise AccountClientError(f"This device can't open the {name} vault.")
        return key

    def _open(self, name: str, stored: dict[str, Any]) -> dict[str, bytes]:
        """Items as the server sent them, opened. An item under a newer generation than the cached key (another
        device rotated the vault meanwhile) makes this fetch the key once more."""
        key = self._key(name)
        blobs = {k: crypto.unb64(v) for k, v in stored.items()}
        for k, b in blobs.items():
            self.digests[(name, k)] = hashlib.sha256(b).hexdigest()
        if any(vault.item_generation(b) != key.generation for b in blobs.values() if len(b) >= 4):
            key = self._key(name, fresh=True)
        return {k: vault.open_item(key, self.account, k, b) for k, b in blobs.items()}

    def items(self, name: str) -> dict[str, bytes]:
        """Every item of a vault, opened."""
        self._key(name)
        try:
            return self._open(name, self._request("POST", "/v1/vaults/items", {"vault": name})["items"])
        except AccountClientError as e:
            if e.status != 413:
                raise
        sizes = {k: v["size"] for k, v in self.list_items(name).items()}  # too large for one answer
        return self.get_items(name, list(sizes), sizes)

    def list_items(self, name: str) -> dict[str, dict[str, Any]]:
        """{item: {"size": sealed bytes, "updated": time, "by": device id}} of a vault, without the values. A server
        without /v1/vaults/list sends the whole vault instead, and the sizes are taken from that."""
        self._key(name)
        try:
            listed = self._request("POST", "/v1/vaults/list", {"vault": name})["items"]
        except AccountClientError as e:
            if e.status != 404:
                raise
            stored = self._request("POST", "/v1/vaults/items", {"vault": name})["items"]
            return {k: {"size": len(crypto.unb64(v)), "updated": 0.0, "by": ""} for k, v in stored.items()}
        return {str(k): {"size": int(v.get("size") or 0), "updated": float(v.get("updated") or 0),
                         "by": str(v.get("by") or "")} for k, v in listed.items() if isinstance(v, dict)}

    def get_items(self, name: str, names: list[str], sizes: dict[str, int] | None = None) -> dict[str, bytes]:
        """Some items of a vault, opened; names that aren't there are left out. They are asked for in batches of
        at most 64 names and about GET_BATCH sealed bytes (sizes: from list_items), so no answer gets too large."""
        self._key(name)
        wanted = [vault.check_name(n) for n in dict.fromkeys(names)]
        out: dict[str, bytes] = {}
        batch: list[str] = []
        total = 0

        def flush() -> bool:
            if not batch:
                return True
            try:
                got = self._request("POST", "/v1/vaults/get", {"vault": name, "names": list(batch)})["items"]
            except AccountClientError as e:
                if e.status != 404:
                    raise
                return False
            out.update(self._open(name, got))
            batch.clear()
            return True

        for n in wanted:
            size = int((sizes or {}).get(n) or 0)
            if batch and (len(batch) >= 64 or total + size > GET_BATCH):
                if not flush():
                    break
                total = 0
            batch.append(n)
            total += size
        else:
            if flush():
                return out
        # an older server: one /items call has everything
        everything = self.items(name)
        return {n: everything[n] for n in wanted if n in everything}

    def get(self, name: str, item: str) -> bytes | None:
        return self.get_items(name, [item]).get(item)

    def put(self, name: str, item: str, value: bytes, expect: str | None = None) -> None:
        """Seal value here and store it in the vault. After a device was removed the server refuses writes to a vault
        until rotate() has moved it to its next key. expect: the item's digest as this device read it (digests), ""
        for "must not exist yet"; the server answers 409 when the item changed since (#1284)."""
        vault.check_name(item)
        for fresh in (False, True):
            key = self._key(name, fresh=fresh)
            if key.generation <= self._owed.get(name, 0):
                key = self._key(name, fresh=True)  # another device may have changed it meanwhile
                if key.generation <= self._owed.get(name, 0):
                    raise AccountClientError("The vault's key has to change first: a device was removed.", 409, code="rotate")
            sealed = vault.seal_item(key, self.account, item, value)
            body: dict[str, Any] = {"vault": name, "name": item, "data": crypto.b64(sealed)}
            if expect is not None:
                body["expect"] = expect
            try:
                self._request("POST", "/v1/vaults/put", body)
                self.digests[(name, item)] = hashlib.sha256(sealed).hexdigest()
                return
            except AccountClientError as e:
                # another device may have rotated the vault since the key was cached: once more with the current key
                if fresh or e.status in (401, 403, 409, 413, 429, 507) or self._vault_keys().get(name) == key:
                    raise

    def delete(self, name: str, item: str, expect: str | None = None) -> None:
        body: dict[str, Any] = {"vault": name, "name": vault.check_name(item)}
        if expect is not None:
            body["expect"] = expect
        self._request("POST", "/v1/vaults/delete", body)
        self.digests.pop((name, item), None)

    # ------------------------------------------------------------------------------------------------- device log
    def log_state(self) -> dl.State:
        """The account's devices as its signed device log says, checked here entry by entry and against the head
        this device saw last (devicelog.py). Raises AccountClientError when the log doesn't check out: then nothing
        the server says about the account's devices can be trusted."""
        records = self._request("GET", "/v1/log")["log"]
        try:
            state = dl.replay(self.account, records, self._pin)
        except dl.LogError as e:
            raise AccountClientError(str(e)) from None
        if self._pin != (state.seq, state.head):
            self._pin = (state.seq, state.head)
            self._save()
        return state

    def account_fingerprint(self) -> str:
        """The same on every device of the account: compare it on two screens to know they see one account."""
        return self.log_state().fingerprint

    def _entry(self, action: str, device: str = "", keys: crypto.PublicKeys | None = None,
               kind: str = "") -> dict[str, str]:
        try:
            return dl.make(self.log_state(), self.keys, self.keys.device_id, action, device, keys, kind,
                           now=self._clock())
        except dl.LogError as e:
            raise AccountClientError(str(e)) from None

    # ---------------------------------------------------------------------------------------------------- gateway
    REGISTRY_FRESH = 300.0  # s

    def _senders(self, refresh: bool = False) -> dict[str, ev.Sender]:
        """The devices this one may talk to: the approved devices of the signed device log, never the server's list. Read
        again every few minutes: a device the user removed was trusted here until ALICE was started again."""
        if refresh or not self._registry or time.monotonic() - self._registry_at > self.REGISTRY_FRESH:
            self._registry_at = time.monotonic()
            self._registry = {i: ev.Sender(k, kind, "approved") for i, (k, kind) in self.log_state().approved.items()}
        return self._registry

    def send(self, device_id: str, kind: str, payload: bytes) -> None:
        """Send another device of the account a signed, end-to-end encrypted envelope through the gateway. The
        recipient's keys come from the account's signed device log (log_state), never from the envelope or the
        server's word."""
        to = self._senders().get(device_id) or self._senders(refresh=True).get(device_id)
        if to is None or to.state != "approved" or to.kind == vault.SERVER_KIND:
            raise AccountClientError("That device isn't an approved device of this account.")
        env = ev.seal(self.keys, to.keys, self.account, kind, payload, now=self._clock())
        self._request("POST", "/v1/gateway/send", {"envelope": env})

    def receive(self, wait: float = POLL_WAIT) -> tuple[list[ev.Opened], int]:
        """Envelopes waiting for this device, opened and checked: (the good ones, how many were refused). A refused
        envelope is dropped, never acted on; a sender this device hasn't heard of yet gets one registry refresh."""
        envelopes = self._request("POST", "/v1/gateway/poll", {"wait": wait})["envelopes"]
        if envelopes:
            self._senders()
        good: list[ev.Opened] = []
        refused = 0
        for env in envelopes:
            try:
                sender = ev.route(env)[1]
                if sender not in self._senders():
                    self._senders(refresh=True)
                good.append(ev.open_(env, self.keys, self.account, self._registry.get, self._seen,
                                     now=self._clock()))
            except ev.EnvelopeError:
                refused += 1
        return good, refused

    def peer(self, device_id: str) -> ev.Sender | None:
        """An approved device of the account as the signed device log has it, or None."""
        return self._senders().get(device_id)

    def online(self) -> list[str]:
        """Ids of the account's devices that are connected to the gateway now."""
        return list(self._request("GET", "/v1/gateway/online")["online"])

