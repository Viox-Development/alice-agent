"""Passkey (WebAuthn) sign-in for the account API (#1054), verified with py_webauthn.

A passkey replaces the password and the authenticator code, never a device's approval: the device still sends its
own keys and signs the request, and a device the account doesn't know yet stays pending until an approved device
approves it, exactly as after a password sign-in (the one exception, as on the sign-in page: the first device of an account
that was made in a browser). Only an approved device (a signed request) adds a passkey.

The relying party is the server's public name: `[server] public_host` in <ALICE_SERVER_ROOT or ALICE_HOME>/config.toml,
or ALICE_PUBLIC_HOST when the config has none. Without one, passkeys are off and the routes say so. Allowed origins:
https://<public_host>, and with `[server] android_cert_sha256` (the SHA-256 of the APK signing certificate) the ALICE
Android app, which /.well-known/assetlinks.json then vouches for. Challenges live in memory only: single use, five
minutes, bound to the device keys (and for registration the account) that asked for them.
"""

from __future__ import annotations

import json
import os
import re
import sys
import threading
import tomllib
from collections import deque
from pathlib import Path
from typing import Any

from webauthn import (
    generate_authentication_options, generate_registration_options, options_to_json, verify_authentication_response,
    verify_registration_response,
)
from webauthn.helpers import parse_authentication_credential_json, parse_registration_credential_json
from webauthn.helpers.cose import COSEAlgorithmIdentifier
from webauthn.helpers.structs import (
    AuthenticatorSelectionCriteria, AuthenticatorTransport, CredentialDeviceType, PublicKeyCredentialDescriptor,
    ResidentKeyRequirement, UserVerificationRequirement,
)

from alice.account import api, crypto, link, store

ANDROID_PACKAGE = "com.hayatexe.alice"
PREFIX = "/v1/passkeys"
ACTIONS = ("register/begin", "register/finish", "login/begin", "login/finish", "remove")
TTL = 300  # seconds a challenge stays good
MAX_KEYS = 16  # passkeys per account
MAX_PENDING = 10_000  # challenges in memory, all accounts together
REQUESTS_PER_MINUTE = 60  # passkey requests per address
MAX_BODY = 64 * 1024  # an attestation is a few KB
RP_NAME = "ALICE Lumière"
FAILED = "Passkey verification failed. Try again."
OFF = "Passkeys aren't available on this server: it has no public name ([server] public_host in its config.toml)."
UV = UserVerificationRequirement.REQUIRED
ALGORITHMS = [COSEAlgorithmIdentifier.ECDSA_SHA_256, COSEAlgorithmIdentifier.EDDSA,
              COSEAlgorithmIdentifier.RSASSA_PKCS1_v1_5_SHA_256]
TRANSPORTS = {t.value for t in AuthenticatorTransport}
_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")


# ------------------------------------------------------------------------------------------------------ settings

def rp_id(host: Any) -> str:
    """The relying party id for a public_host setting: a DNS name, lower case; "" when it is empty."""
    if not isinstance(host, str):
        raise ValueError("[server] public_host must be text")
    host = host.strip().lower()
    if not host:
        return ""
    labels = host.split(".")
    if (len(host) > 253 or len(labels) < 2 or not all(_LABEL.fullmatch(part) for part in labels)
            or not labels[-1][0].isalpha()):
        raise ValueError("[server] public_host must be the server's DNS name, without scheme, port or path "
                         "(for example alice.example.com)")
    return host


def cert_digest(value: Any) -> bytes:
    """The android_cert_sha256 setting as 32 bytes ("" -> b""). Hex as apksigner or keytool print it, colons allowed."""
    if value in (None, ""):
        return b""
    text = str(value).strip().replace(":", "").lower()
    if not re.fullmatch(r"[0-9a-f]{64}", text):
        raise ValueError("[server] android_cert_sha256 must be the SHA-256 of the APK signing certificate (64 hex digits)")
    return bytes.fromhex(text)


def server_settings(root: Path) -> tuple[str, bytes]:
    """(public_host, android_cert_sha256) from the server's config.toml, ALICE_PUBLIC_HOST as the fallback host."""
    path = Path(os.environ.get("ALICE_SERVER_ROOT") or root) / "config.toml"
    config = tomllib.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else {}
    server = config.get("server", {})
    if not isinstance(server, dict):
        raise ValueError("[server] in config.toml must be a table")
    host = rp_id(server.get("public_host") or os.environ.get("ALICE_PUBLIC_HOST", ""))
    return host, cert_digest(server.get("android_cert_sha256", ""))


def enable(owner: api.AccountAPI, root: Path) -> Passkeys | None:
    """Turn passkeys on for owner from the server's settings. A bad setting leaves them off (and says why) rather than
    keeping the whole account server, password sign-in included, from starting."""
    try:
        host, cert = server_settings(root)
    except (OSError, ValueError, tomllib.TOMLDecodeError) as e:
        print(f"Passkeys are off: {e}", file=sys.stderr, flush=True)
        owner.passkeys = None
        return None
    owner.passkeys = Passkeys(owner, host, cert) if host else None
    return owner.passkeys


def routes(owner: api.AccountAPI) -> dict[tuple[str, str], Any]:
    """The passkey routes of owner; with passkeys off they answer 404 with the reason."""
    handler = owner.passkeys.handle if owner.passkeys else _off
    return {("POST", f"{PREFIX}/{action}"): handler for action in ACTIONS} | {("GET", PREFIX): handler}


def _off(*_args: Any) -> dict[str, Any]:
    raise api._Fail(404, OFF)


# -------------------------------------------------------------------------------------------------------- server

class Passkeys:
    def __init__(self, owner: api.AccountAPI, host: str, android_cert: bytes = b""):
        self.api = owner
        self.store = owner.store
        self.host = rp_id(host)
        if not self.host:
            raise ValueError(OFF)
        self.store.passkeys_of = self.host
        self.android_cert = android_cert
        self.origins = ["https://" + self.host]
        if android_cert:
            self.origins.append("android:apk-key-hash:" + crypto.b64(android_cert))
        self._pending: dict[str, tuple[float, tuple, bytes]] = {}
        self._requests: deque[tuple[float, str]] = deque()
        self._lock = threading.Lock()

    def assetlinks(self) -> list[dict[str, Any]] | None:
        """/.well-known/assetlinks.json: lets the Android app use this server's passkeys. None without a certificate."""
        if not self.android_cert:
            return None
        fingerprint = ":".join(f"{b:02X}" for b in self.android_cert)
        return [{"relation": ["delegate_permission/common.get_login_creds"],
                 "target": {"namespace": "android_app", "package_name": ANDROID_PACKAGE,
                            "sha256_cert_fingerprints": [fingerprint]}}]

    # ------------------------------------------------------------------------------------------------- plumbing
    def _limit(self, address: str, now: float) -> None:
        with self._lock:
            while self._requests and self._requests[0][0] <= now - 60:
                self._requests.popleft()
            if len(self._requests) >= 8192 or sum(ip == address for _, ip in self._requests) >= REQUESTS_PER_MINUTE:
                raise api._Fail(429, "Too many passkey requests. Try again later.")
            self._requests.append((now, address))
        # Nothing about failures: a passkey can't be guessed, and many people can share one address, so one of them
        # must not be able to keep the others from signing in.

    def _begin(self, options: Any, binding: tuple) -> dict[str, Any]:
        now = self.api._clock()
        with self._lock:
            for key in [k for k, (end, _, _) in self._pending.items() if end <= now]:
                del self._pending[key]
            if len(self._pending) >= MAX_PENDING:
                raise api._Fail(429, "Too many passkey requests. Try again later.")
            self._pending[crypto.b64(options.challenge)] = (now + TTL, binding, options.challenge)
        return {"publicKey": json.loads(options_to_json(options))}

    def _consume(self, raw: dict, binding: tuple) -> bytes:
        """The challenge this answer is for, spent now whatever comes next. Only its own device may spend it."""
        client = json.loads(crypto.unb64(raw["response"]["clientDataJSON"]))
        if not isinstance(client, dict):
            raise ValueError(FAILED)
        challenge = client.get("challenge")
        with self._lock:
            entry = self._pending.pop(challenge, None) if isinstance(challenge, str) else None
        if (entry is None or entry[0] <= self.api._clock() or entry[1] != binding
                or client.get("crossOrigin") is True or "topOrigin" in client):  # embedded in another site's frame
            raise ValueError(FAILED)
        return entry[2]

    @staticmethod
    def _credential(data: dict) -> dict:
        raw = data["credential"]
        if (not isinstance(raw, dict) or raw.get("type") != "public-key" or raw.get("id") != raw.get("rawId")
                or not isinstance(raw["id"], str) or not 1 <= len(raw["id"]) <= 1366
                or crypto.b64(crypto.unb64(raw["id"])) != raw["id"] or not isinstance(raw.get("response"), dict)):
            raise ValueError(FAILED)
        return raw

    # --------------------------------------------------------------------------------------------------- routes
    def handle(self, method, path, headers, body, data, address) -> dict[str, Any]:
        origin = headers.get("origin")
        if (origin is not None and origin != self.origins[0]) or \
                headers.get("host", self.host).lower() not in (self.host, self.host + ":443"):
            raise api._Fail(403, "Use the server's own address for passkeys.")
        if len(body) > MAX_BODY:
            raise api._Fail(413, "The request is too large.")
        address = address[:64]
        self._limit(address, self.api._clock())
        request = (method, path, headers, body)
        action = path[len(PREFIX):]
        if action.startswith("/login/"):
            keys = api._keys(data)
            self.api._check_proof(keys, *request)
            binding = ("login", keys.sign, keys.box)
            if action == "/login/begin":
                return self.begin_login(binding)
            return self._login(data, keys, binding, address)

        account, device = self.api._approved(*request)
        if device.kind == "server":
            raise api._Fail(403, "Use a personal device.")
        scope = (account, self.host)
        if action == "":
            rows = self.store._rows("SELECT id, created, last_used, transports, multi_device FROM passkeys"
                                    " WHERE account = ? AND rp = ? ORDER BY created", scope)
            return {"rp_id": self.host, "passkeys": [
                {"id": i, "created": c, "last_used": u, "transports": json.loads(t), "synced": bool(m)}
                for i, c, u, t, m in rows]}
        # Not without proof that it's the owner at this device: a passkey signs in from anywhere. An answer that comes
        # within a challenge's life counts as fresh when its question was.
        self.api.links.need_fresh(account, device, link.FRESH + (TTL if action == "/register/finish" else 0))
        if action == "/remove":
            with self.store._tx() as db:
                self.store._approved(account, device.id)  # not revoked since the request came in
                gone = db.execute("DELETE FROM passkeys WHERE account = ? AND rp = ? AND id = ?",
                                  (*scope, api._text(data, "id", 1400))).rowcount
                if not gone:
                    raise api._Fail(400, "No such passkey.")
                if self.store._count_ways(db, account) < 1:
                    raise api._Fail(400, "Add another way to sign in first: this is the only one.")
                self.store._log(db, self.api._clock(), account, device.id, "passkey-remove", True, address)
            return {}
        binding = ("register", device.keys.sign, device.keys.box, account)
        if action == "/register/begin":
            name = self.store._row("SELECT name FROM accounts WHERE id = ?", (account,))[0]
            return self.begin_registration(account, name, binding)
        return self._register(data, binding, account, device.id, address)

    def begin_login(self, binding: tuple) -> dict[str, Any]:
        return self._begin(generate_authentication_options(
            rp_id=self.host, timeout=TTL * 1000, user_verification=UV), binding)

    def begin_registration(self, account: str, name: str, binding: tuple) -> dict[str, Any]:
        """Options for a new passkey of account (which may not exist yet: the sign-in page makes the account with it).
        name: what the browser shows beside the passkey."""
        rows = self.store._rows("SELECT id, transports FROM passkeys WHERE account = ? AND rp = ?", (account, self.host))
        if len(rows) >= MAX_KEYS:
            raise api._Fail(400, "Remove an old passkey first.")
        return self._begin(generate_registration_options(
            rp_id=self.host, rp_name=RP_NAME, user_id=account.encode(), user_name=name, user_display_name=name,
            timeout=TTL * 1000, supported_pub_key_algs=ALGORITHMS,
            authenticator_selection=AuthenticatorSelectionCriteria(
                resident_key=ResidentKeyRequirement.REQUIRED, user_verification=UV),
            exclude_credentials=[PublicKeyCredentialDescriptor(
                id=crypto.unb64(i), transports=[AuthenticatorTransport(t) for t in json.loads(ts)])
                for i, ts in rows],
        ), binding)

    def verify_registration(self, data: dict, binding: tuple) -> store.Passkey:
        """The new passkey an authenticator made for begin_registration(). ValueError when it doesn't check out."""
        try:
            raw = self._credential(data)
            challenge = self._consume(raw, binding)
            if raw.get("clientExtensionResults", {}).get("credProps", {}).get("rk", True) is not True:
                raise ValueError(FAILED)  # residentKey is required: the passkey must be discoverable
            verified = verify_registration_response(
                credential=parse_registration_credential_json(raw), expected_challenge=challenge,
                expected_rp_id=self.host, expected_origin=self.origins, require_user_presence=True,
                require_user_verification=True, supported_pub_key_algs=ALGORITHMS)
            if crypto.b64(verified.credential_id) != raw["id"] or len(verified.credential_public_key) > 2048:
                raise ValueError(FAILED)
            given = raw["response"].get("transports") or []
            transports = sorted({t for t in given if t in TRANSPORTS}) if isinstance(given, list) else []
        except Exception:  # parsing errors from JSON, CBOR or COSE never cross the wire
            raise ValueError(FAILED) from None
        return store.Passkey(raw["id"], self.host, verified.credential_public_key, verified.sign_count,
                             json.dumps(transports),
                             verified.credential_device_type == CredentialDeviceType.MULTI_DEVICE)

    def _register(self, data, binding, account, device, address) -> dict[str, Any]:
        try:
            key = self.verify_registration(data, binding)
        except ValueError:
            with self.store._tx() as db:
                self.store._log(db, self.api._clock(), account, device, "passkey-register", False, address)
            raise api._Fail(400, FAILED) from None
        with self.store._tx() as db:
            self.store._approved(account, device)  # not revoked while the authenticator was answering
            now = self.api._clock()
            count = db.execute("SELECT COUNT(*) FROM passkeys WHERE account = ? AND rp = ?",
                               (account, self.host)).fetchone()[0]
            try:
                if count >= MAX_KEYS:
                    raise store.AccountError(FAILED)
                self.store._add_passkey(db, account, device, key, now)
            except store.AccountError:
                self.store._log(db, now, account, device, "passkey-register", False, address)
                raise store._Refuse(store.AccountError(FAILED)) from None
            self.store._log(db, now, account, device, "passkey-register", True, address)
        return {"id": key.id}

    def verify_login(self, data: dict, binding: tuple, device: str, address: str) -> str:
        """The account a passkey signs in to. Its counter is spent here; a failure counts and raises SignInError."""
        account = None
        try:
            raw = self._credential(data)
            row = self.store._row("SELECT account, public_key, sign_count, multi_device FROM passkeys"
                                  " WHERE id = ? AND rp = ?", (raw["id"], self.host))
            if row is not None:
                account = row[0]  # from here a failure is logged for this account, like a wrong password
            challenge = self._consume(raw, binding)
            if row is None:
                raise ValueError(FAILED)
            account, public_key, count, multi = row
            credential = parse_authentication_credential_json(raw)
            if credential.response.user_handle != account.encode():
                raise ValueError(FAILED)
            verified = verify_authentication_response(
                credential=credential, expected_challenge=challenge, expected_rp_id=self.host,
                expected_origin=self.origins, credential_public_key=public_key, credential_current_sign_count=count,
                require_user_verification=True)
            if (verified.credential_device_type == CredentialDeviceType.MULTI_DEVICE) != bool(multi):
                raise ValueError(FAILED)  # backup eligibility never changes for one credential
            new = verified.new_sign_count
            # Inside one transaction: a removal or a newer counter that came in meanwhile wins.
            with self.store._tx() as db:
                used = db.execute(
                    "UPDATE passkeys SET sign_count = ?, last_used = ? WHERE id = ? AND rp = ? AND account = ?"
                    " AND public_key = ? AND (sign_count < ? OR (sign_count = 0 AND ? = 0))",
                    (new, self.api._clock(), raw["id"], self.host, account, public_key, new, new)).rowcount
            if not used:
                raise ValueError(FAILED)
        except Exception:
            self.store._failed(account, device, address, self.api._clock(), "passkey")
            raise store.SignInError(FAILED) from None
        return account

    def _login(self, data, keys: crypto.PublicKeys, binding, address) -> dict[str, Any]:
        name, kind = data.get("device_name"), data.get("kind")
        if not isinstance(name, str) or len(name) > 128 or kind not in ("phone", "desktop", "pc"):
            raise store.SignInError(FAILED)
        account = self.verify_login(data, binding, keys.device_id, address)
        try:
            # The first device of an account that a browser made has nobody to wait for: a passkey is enough for it, as on
            # the sign-in page (second.py). Every other new device waits.
            _, device, tokens = self.store.admit(account, "passkey", keys, name, kind, address, data["credential"]["id"],
                                                 first=self.api.links.second.access.no_device_yet(account))
        except store.AccountError:  # a revoked device, or another account's
            self.store._failed(account, keys.device_id, address, self.api._clock(), "passkey")
            raise store.SignInError(FAILED) from None
        return {"account": account, "device": api._device(device), "tokens": api._tokens(tokens)}
