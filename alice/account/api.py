"""The account server's HTTP API (#1054): JSON over HTTPS for sign-up, sign-in, devices and the vaults.

Every request that acts for a device is signed by that device: the headers carry the time and a signature over the
method, path, time and body, so a copied access token (or a whole copied request, after a minute) is of no use
without the device's key. Tokens only travel in the Authorization header, never in a URL.

AccountAPI.handle() is the whole API with no sockets, so the tests drive it directly; serve() puts it behind a
threading HTTP server that only listens on the loopback address unless it is given a TLS certificate."""

from __future__ import annotations

import json
import secrets
import ssl
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import TYPE_CHECKING, Any

from alice.account import crypto, passkey_page, passwords, store, vault
from alice.account import envelope as ev
from alice.account import gateway as gw
from alice.localhttp import LocalThreadingHTTPServer

if TYPE_CHECKING:
    from alice.account.passkeys import Passkeys

MAX_BODY = 4 * 1024 * 1024
MAX_GET_ITEMS = 64  # items per /v1/vaults/get
MAX_GET_BYTES = 3 * 1024 * 1024  # sealed bytes per /v1/vaults/get: their base64 stays under MAX_BODY
CLOCK_SKEW = 60  # seconds a signed request may be early or late
SIGNUPS_PER_HOUR = 5  # per address
LOOPBACK = ("127.0.0.1", "::1", "localhost")


@dataclass(frozen=True)
class Response:
    status: int
    body: Any
    stream: Any = None  # only signed cloud app events; closed by the HTTP writer


class _Fail(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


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
                 gateway: gw.Gateway | None = None):
        self.store = accounts
        self.max_accounts = 0  # [server] max_accounts: 0 means no limit (sign-up is open, #1271)
        self.gateway = gateway or gw.Gateway(clock)
        self.server_keys = server_keys
        self._on_signup = on_signup
        self._clock = clock
        self._signups: dict[str, list[float]] = {}
        self._writes: dict[str, tuple[float, float, float]] = {}  # account: (when, writes left, bytes left)
        self._lock = threading.Lock()
        self.passkeys: Passkeys | None = None  # set by passkeys.enable() when the server has a public_host

    # -------------------------------------------------------------------------------------------------- plumbing

    def handle(self, method: str, path: str, headers: dict[str, str], body: bytes, address: str) -> Response:
        headers = {k.lower(): v for k, v in headers.items()}
        try:
            if len(body) > MAX_BODY:
                raise _Fail(413, "The request is too large.")
            if path.startswith("/v1/app/"):
                account, device = self._approved(method, path, headers, body)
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
            data = json.loads(body or b"{}") if method.upper() != "GET" else {}
            if not isinstance(data, dict):
                raise _Fail(400, "Bad request.")
            return Response(200, route(method.upper(), path, headers, body, data, address))
        except _Fail as e:
            return Response(e.status, {"error": str(e)})
        except store.SignInError as e:
            return Response(401, {"error": str(e)})
        except store.QuotaError as e:
            return Response(507, {"error": str(e)})
        except store.ConflictError as e:
            return Response(409, {"error": str(e)})
        except (store.AccountError, vault.VaultError, passwords.PasswordError, gw.GatewayError) as e:
            return Response(400, {"error": str(e)})
        except (json.JSONDecodeError, UnicodeDecodeError):
            return Response(400, {"error": "Bad request."})

    def _routes(self) -> dict[tuple[str, str], Callable[..., dict[str, Any]]]:
        from alice.account import passkeys

        return {
            **passkeys.routes(self),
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
        if headers.get("x-alice-device") != keys.device_id or not stamp.isdigit() or not 16 <= len(nonce) <= 64:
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

    def _auth(self, method: str, path: str, headers: dict, body: bytes) -> tuple[str, store.Device]:
        auth = headers.get("authorization", "")
        found = self.store.check_access(auth[7:]) if auth.startswith("Bearer ") else None
        if found is None:
            raise _Fail(401, "Sign in again.")
        account, device_id = found
        device = self.store.device(account, device_id)
        if device is None:
            raise _Fail(401, "Sign in again.")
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
        return {"version": 1, "keys": self.server_keys.to_dict()}

    def _new_totp(self, *_args) -> dict[str, Any]:
        secret = passwords.new_totp_secret()
        return {"secret": crypto.b64(secret), "text": passwords.totp_secret_text(secret)}

    def _signup(self, method, path, headers, body, data, address) -> dict[str, Any]:
        keys = _keys(data)
        self._check_proof(keys, method, path, headers, body)
        now = self._clock()
        # Tries in memory (a wrong code counts too), and the accounts made, from the sign-in log: those still count
        # after a restart of the account server (#1271).
        made = self.store.signups_from(address, now - 3600)
        if self.max_accounts and self.store.account_count() >= self.max_accounts:
            raise _Fail(403, "This server isn't taking new accounts.")
        with self._lock:
            recent = [t for t in self._signups.get(address, []) if t > now - 3600]
            if len(recent) >= SIGNUPS_PER_HOUR or made >= SIGNUPS_PER_HOUR:
                raise _Fail(429, "Too many new accounts from here; try again later.")
            self._signups[address] = recent + [now]
        account, tokens = self.store.create_account(
            _text(data, "name", 64), _text(data, "password"), _blob(data.get("totp_secret")),
            _text(data, "totp_code", 16), keys, _text(data, "device_name", 128), _text(data, "kind", 16), address)
        if self._on_signup:
            self._on_signup(account)
        return {"account": account, "tokens": _tokens(tokens)}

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
        return {"devices": [_device(d) for d in self.store.devices(account)]}

    def _approval_code(self, method, path, headers, body, data, address) -> dict[str, Any]:
        account, device = self._auth(method, path, headers, body)
        return {"code": self.store.request_approval(account, device.id)}

    def _approve(self, method, path, headers, body, data, address) -> dict[str, Any]:
        account, device = self._auth(method, path, headers, body)
        new = self.store.approve(account, device.id, _text(data, "device", 64), _text(data, "code", 32),
                                 data.get("record"))
        return {"device": _device(new)}

    def _revoke(self, method, path, headers, body, data, address) -> dict[str, Any]:
        account, device = self._auth(method, path, headers, body)
        removed = _text(data, "device", 64)
        self.store.revoke(account, device.id, removed, data.get("record"))
        self.gateway.forget(account, removed)
        return {}

    def _signins(self, method, path, headers, body, data, address) -> dict[str, Any]:
        account, _ = self._approved(method, path, headers, body)  # the addresses of every sign-in (#1281)
        return {"signins": [s.__dict__ for s in self.store.sign_ins(account)]}

    def _vaults(self, method, path, headers, body, data, address) -> dict[str, Any]:
        account, device = self._auth(method, path, headers, body)
        held = self.store.vault_keys(account, device.id)
        return {"vaults": {n: {"generation": g, "rotate": r, "key": crypto.b64(held[n][1]) if n in held else None}
                           for n, (g, r) in self.store.vault_generations(account).items()}}

    def _create_vaults(self, method, path, headers, body, data, address) -> dict[str, Any]:
        account, device = self._auth(method, path, headers, body)
        keys = data.get("keys")
        if not isinstance(keys, dict):
            raise _Fail(400, "Bad data.")
        self.store.create_vaults(account, device.id, {str(n): _blobs(w) for n, w in keys.items()},
                                 _blobs(data.get("recovery")), _blob(data.get("verifier")), data.get("record"))
        return {}

    def _add_keys(self, method, path, headers, body, data, address) -> dict[str, Any]:
        account, device = self._auth(method, path, headers, body)
        self.store.add_vault_keys(account, device.id, _text(data, "device", 64), _blobs(data.get("keys")))
        return {}

    def _held_vault(self, method, path, headers, body, data) -> tuple[str, str]:
        account, device = self._auth(method, path, headers, body)
        name = _text(data, "vault", 16)
        if name not in self.store.vault_keys(account, device.id):
            raise _Fail(403, "This device doesn't hold that vault.")
        return account, name

    def _items(self, method, path, headers, body, data, address) -> dict[str, Any]:
        account, name = self._held_vault(method, path, headers, body, data)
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
                          _blobs(data.get("items")), _blob(data.get("recovery")))
        return {}

    def _recovery(self, method, path, headers, body, data, address) -> dict[str, Any]:
        account, device = self._auth(method, path, headers, body)
        held = self.store.recovery_keys(account, device.id, _blob(data.get("verifier")), data.get("record"))
        return {"vaults": {n: {"generation": g, "recovery": crypto.b64(w)} for n, (g, w) in held.items()}}

    def _replace_recovery(self, method, path, headers, body, data, address) -> dict[str, Any]:
        account, device = self._auth(method, path, headers, body)
        self.store.replace_recovery(account, device.id, _blobs(data.get("recovery")), _blob(data.get("verifier")),
                                    data.get("record"))
        return {}


# ------------------------------------------------------------------------------------------------------- serving

def _handler(api: AccountAPI, trust_proxy: bool) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        server_version = "ALICE"
        sys_version = ""

        def _run(self) -> None:
            if self.command == "GET" and api.passkeys and passkey_page.serve(self, api.passkeys):
                return
            length = int(self.headers.get("Content-Length") or 0)
            if length > MAX_BODY:
                self._send(Response(413, {"error": "The request is too large."}))
                return
            body = self.rfile.read(length) if length else b""
            address = self.client_address[0]
            if trust_proxy and address in LOOPBACK:
                address = (self.headers.get("X-Forwarded-For") or address).split(",")[-1].strip()
            self._send(api.handle(self.command, self.path, dict(self.headers.items()), body, address))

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
    server = LocalThreadingHTTPServer((host, port), _handler(api, trust_proxy))
    if cert:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(cert, key or None)
        server.socket = context.wrap_socket(server.socket, server_side=True)
    return server
