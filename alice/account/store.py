"""The server's account database (#1054 step 2): accounts, devices, tokens, device approvals and the sign-in log.

Only the server uses this. Everything secret is kept so that a copy of the database alone is of no use:

* passwords are Argon2id hashes with a pepper that is not in the database;
* TOTP secrets are encrypted with a key that is not in the database (both come from the server's secret);
* access and refresh tokens are stored as SHA-256 hashes; a refresh token is bound to its device's key, so a stolen
  refresh token can't be used without the device, and a refresh token that is used twice ends its whole family;
* a device signed in with a password starts as pending: an approved device of the account has to approve it with a
  short code shown on both screens and a signed entry in the account's device log (devicelog.py), which every device
  checks for itself, so the server's own word never makes a device trusted.

Failed sign-ins lock the account for a growing time and are limited per address, and every attempt is logged."""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import sqlite3
import threading
import time
from collections.abc import Callable, Iterable
from typing import Any
from dataclasses import dataclass, fields
from pathlib import Path

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from alice.account import crypto, passwords, vault
from alice.account import devicelog as dl

ACCESS_TTL = 15 * 60
REFRESH_TTL = 30 * 24 * 3600
APPROVAL_TTL = 5 * 60
APPROVAL_TRIES = 5
LOCK_AFTER = 5  # failed sign-ins in a row before the account is locked
LOCK_FIRST = 60.0
LOCK_MAX = 3600.0
ADDRESS_WINDOW = 15 * 60
ADDRESS_LIMIT = 20  # failed sign-ins from one address in the window
NAME_RE = re.compile(r"[a-z0-9][a-z0-9._-]{2,31}")
KINDS = dl.KINDS
APPROVAL_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O or 1/I to misread
APPROVAL_LENGTH = 8  # 40 bits: five tries in five minutes can't guess it
ORPHAN_PART_AGE = 86400.0  # s before the parts of a multi-part item with no head are deleted (a write still going on
#                            writes its parts first and its head last, so a young headless part may be one)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    password TEXT NOT NULL,
    totp BLOB NOT NULL,
    totp_last INTEGER NOT NULL DEFAULT -1,
    failures INTEGER NOT NULL DEFAULT 0,
    locked_until REAL NOT NULL DEFAULT 0,
    created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS devices (
    id TEXT PRIMARY KEY,
    account TEXT NOT NULL REFERENCES accounts(id),
    name TEXT NOT NULL,
    kind TEXT NOT NULL,
    sign BLOB NOT NULL,
    box BLOB NOT NULL,
    state TEXT NOT NULL,
    approved_by TEXT,
    added REAL NOT NULL,
    last_seen REAL NOT NULL,
    revoked REAL
);
CREATE INDEX IF NOT EXISTS devices_account ON devices(account);
CREATE TABLE IF NOT EXISTS tokens (
    hash BLOB PRIMARY KEY,
    kind TEXT NOT NULL,
    account TEXT NOT NULL,
    device TEXT NOT NULL,
    family TEXT NOT NULL,
    expires REAL NOT NULL,
    used INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS tokens_device ON tokens(device);
CREATE INDEX IF NOT EXISTS tokens_family ON tokens(family);
CREATE TABLE IF NOT EXISTS approvals (
    device TEXT PRIMARY KEY,
    account TEXT NOT NULL,
    code BLOB NOT NULL,
    expires REAL NOT NULL,
    tries INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS signins (
    at REAL NOT NULL,
    account TEXT,
    device TEXT,
    method TEXT NOT NULL,
    ok INTEGER NOT NULL,
    address TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS signins_account ON signins(account, at);
CREATE INDEX IF NOT EXISTS signins_address ON signins(address, at);
CREATE TABLE IF NOT EXISTS vaults (
    account TEXT NOT NULL REFERENCES accounts(id),
    vault TEXT NOT NULL,
    generation INTEGER NOT NULL,
    rotate INTEGER NOT NULL DEFAULT 0,
    recovery BLOB,
    PRIMARY KEY (account, vault)
);
CREATE TABLE IF NOT EXISTS vault_keys (
    account TEXT NOT NULL,
    vault TEXT NOT NULL,
    generation INTEGER NOT NULL,
    device TEXT NOT NULL,
    wrapped BLOB NOT NULL,
    PRIMARY KEY (account, vault, generation, device)
);
CREATE TABLE IF NOT EXISTS vault_items (
    account TEXT NOT NULL,
    vault TEXT NOT NULL,
    name TEXT NOT NULL,
    data BLOB NOT NULL,
    updated REAL NOT NULL,
    by TEXT NOT NULL,
    PRIMARY KEY (account, vault, name)
);
CREATE TABLE IF NOT EXISTS recovery (
    account TEXT PRIMARY KEY REFERENCES accounts(id),
    verifier BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS device_log (
    account TEXT NOT NULL REFERENCES accounts(id),
    seq INTEGER NOT NULL,
    record TEXT NOT NULL,
    PRIMARY KEY (account, seq)
);
CREATE TABLE IF NOT EXISTS used_proofs (
    digest BLOB PRIMARY KEY,
    at REAL NOT NULL
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS used_proofs_at ON used_proofs(at);
"""
SERVER = "server"  # the server's place in vault_keys: one key pair for every account, so not a row in devices


class _Replayed(Exception):
    pass


class _ForeignDevice(Exception):
    pass


class AccountError(Exception):
    """A request the store refuses; the message is safe to show to the user."""


class QuotaError(AccountError):
    """A write the account's vault limits don't allow (VaultLimits)."""


class ConflictError(AccountError):
    """A conditional vault write (expect) whose item changed since the writer read it (#1284)."""


def _check_expect(db: Any, account: str, name: str, item: str, expect: str | None) -> None:
    """expect: the SHA-256 (hex) of the sealed item the writer last read, "" for "must not exist yet", None for no
    condition. Checked inside the write's transaction, so of two writes based on the same read only the first passes."""
    if expect is None:
        return
    row = db.execute("SELECT data FROM vault_items WHERE account = ? AND vault = ? AND name = ?",
                     (account, name, item)).fetchone()
    have = hashlib.sha256(row[0]).hexdigest() if row is not None else ""
    if have != expect:
        raise ConflictError("The item changed since it was read.")


@dataclass(frozen=True)
class VaultLimits:
    """How much one account may keep in its vaults and how fast it may write: [server] vault_* in the server's
    config.toml (serve.vault_limits). The account database, every account's data and the backups share one disk, so
    without them one account could fill it and stop every other."""

    # Sealed bytes of both vaults together: the memory sync keeps up to 256 MB, old blobs stay a day after they are
    # replaced, and logins and the chat list come on top.
    vault_max_bytes: int = 1024 * 1024 * 1024
    # Items of both vaults together: up to 20,000 memory files, their parts, and the rest.
    vault_max_items: int = 50_000
    # Writes (put and delete) per minute through the API; one device writing one item after the other stays under it.
    vault_writes_per_minute: int = 1200
    # Sealed bytes written per hour through the API: a first full memory upload fits in it.
    vault_write_bytes_per_hour: int = 1024 * 1024 * 1024

    @classmethod
    def from_table(cls, table: dict[str, Any]) -> "VaultLimits":
        """The known keys of a [server] table; a missing value, or one that isn't a positive whole number, keeps the
        default (a typo never turns a limit off)."""
        out: dict[str, int] = {}
        for f in fields(cls):
            value = table.get(f.name)
            if isinstance(value, int) and not isinstance(value, bool) and value > 0:
                out[f.name] = value
        return cls(**out)


class SignInError(AccountError):
    """A failed sign-in. The message is the same whatever was wrong, so it doesn't tell which accounts exist."""

    def __init__(self, message: str = "Sign-in failed. Check the name, password and code, or try again later."):
        super().__init__(message)


@dataclass(frozen=True)
class Device:
    id: str
    account: str
    name: str
    kind: str
    keys: crypto.PublicKeys
    state: str  # "approved", "pending" or "revoked"
    approved_by: str | None
    added: float
    last_seen: float


@dataclass(frozen=True)
class Tokens:
    access: str
    refresh: str
    access_expires: float
    refresh_expires: float


@dataclass(frozen=True)
class SignIn:
    at: float
    device: str | None
    method: str
    ok: bool
    address: str


def _derive(secret: bytes, label: bytes) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=b"ALICE-account-server-v1 " + label).derive(secret)


def _hash_token(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


def _hash_code(code: str) -> bytes:
    return hashlib.sha256(b"device-approval " + code.encode()).digest()


def normalize_code(code: str) -> str:
    """The approval code as typed: case and spaces or dashes don't matter, and 0/1 are read as O/I."""
    return re.sub(r"[\s-]", "", code).upper().replace("0", "O").replace("1", "I")


class AccountStore:
    def __init__(self, path: Path, secret: bytes, clock: Callable[[], float] = time.time,
                 limits: VaultLimits | None = None):
        if len(secret) != 32:
            raise ValueError("the server secret must be 32 bytes")
        self.limits = limits or VaultLimits()
        self._pepper = _derive(secret, b"password-pepper")
        self._totp_key = _derive(secret, b"totp-at-rest")
        self._clock = clock
        self._lock = threading.RLock()  # one connection for every server thread: reads take it too
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        new = not path.exists()
        self._db = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        if new:
            path.chmod(0o600)
        self._db.execute("PRAGMA foreign_keys = ON")
        self._db.execute("PRAGMA journal_mode = WAL")
        self._db.executescript(_SCHEMA)

    def close(self) -> None:
        with self._lock:  # never while another thread is inside a query: sqlite would crash, not raise
            self._db.close()

    def use_proof(self, proof: bytes, now: float, keep: float) -> bool:
        """Record a signed request's proof as used; False when it was used before. Kept in the database, not only in
        memory, so a restart of the API inside the acceptance window doesn't forget them (#1516). Proofs older than
        `keep` seconds are dropped: their time stamp is refused anyway."""
        digest = hashlib.sha256(proof).digest()
        with self._tx() as db:
            db.execute("DELETE FROM used_proofs WHERE at < ?", (now - keep,))
            return db.execute("INSERT OR IGNORE INTO used_proofs (digest, at) VALUES (?, ?)",
                              (digest, now)).rowcount == 1

    def _tx(self):
        return _Transaction(self._db, self._lock)

    def _row(self, sql: str, args: tuple = ()) -> Any:
        with self._lock:
            return self._db.execute(sql, args).fetchone()

    def _rows(self, sql: str, args: tuple = ()) -> list[Any]:
        with self._lock:
            return self._db.execute(sql, args).fetchall()

    # Accounts ---------------------------------------------------------------------------------------------------

    def create_account(
        self, name: str, password: str, totp_secret: bytes, totp_code: str, device: crypto.PublicKeys, device_name: str,
        kind: str, address: str,
    ) -> tuple[str, Tokens]:
        """Make an account with its first device, which is approved at once. The TOTP secret must already be in the
        user's authenticator: the code proves it, so nobody is locked out by a secret they never saved."""
        name = name.strip().lower()
        if not NAME_RE.fullmatch(name):
            raise AccountError("The name needs 3 to 32 characters: letters, digits, dot, dash or underscore.")
        passwords.check_new(password, user=name)
        if len(totp_secret) < passwords.TOTP_SECRET_SIZE:
            raise AccountError("The authenticator secret is too short.")
        now = self._clock()
        step = passwords.check_totp(totp_secret, totp_code, now=now)
        if step is None:
            raise AccountError("The authenticator code is wrong; check the time on the phone and try again.")
        stored = passwords.hash_password(password, self._pepper)
        account = "acc_" + secrets.token_hex(12)
        totp = crypto.encrypt(self._totp_key, totp_secret, "totp", aad=account.encode())
        with self._tx() as db:
            if db.execute("SELECT 1 FROM accounts WHERE name = ?", (name,)).fetchone():
                raise AccountError("That name is taken.")
            if db.execute("SELECT 1 FROM devices WHERE id = ?", (device.device_id,)).fetchone():
                raise AccountError("This device's keys are already in use. Reset the device's keys.")
            db.execute(
                "INSERT INTO accounts (id, name, password, totp, totp_last, created) VALUES (?, ?, ?, ?, ?, ?)",
                (account, name, stored, totp, step, now),
            )
            self._insert_device(db, account, device, device_name, kind, "approved", None, now)
            tokens = self._issue(db, account, device.device_id, secrets.token_hex(16), now)
            self._log(db, now, account, device.device_id, "sign-up", True, address)
        return account, tokens

    def account_id(self, name: str) -> str | None:
        row = self._row("SELECT id FROM accounts WHERE name = ?", (name.strip().lower(),))
        return row[0] if row else None

    def account_name(self, account: str) -> str | None:
        row = self._row("SELECT name FROM accounts WHERE id = ?", (account,))
        return row[0] if row else None

    def account_count(self) -> int:
        return int(self._row("SELECT COUNT(*) FROM accounts")[0])

    def signups_from(self, address: str, since: float) -> int:
        """Accounts made from this address since then. Read from the sign-in log, so the limit on new accounts
        holds across restarts of the account server (#1271)."""
        row = self._row("SELECT COUNT(*) FROM signins WHERE method = 'sign-up' AND ok = 1 AND address = ? AND at > ?",
                        (address[:64], since))
        return int(row[0])

    def remove_account(self, account: str) -> bool:
        """Delete every row of the account: its devices and their tokens, the vaults and their items, the device log,
        the recovery key, its sign-ins (they hold addresses) and its passkeys. Returns False when there was no such
        account. Its folder, core and workspace are alice/cloud.py remove_account's to end."""
        with self._tx() as db:
            if not db.execute("SELECT 1 FROM accounts WHERE id = ?", (account,)).fetchone():
                return False
            tables = ["tokens", "approvals", "vault_keys", "vault_items", "vaults", "recovery", "device_log",
                      "signins"]
            if db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'passkeys'").fetchone():
                tables.append("passkeys")  # made only on a server with passkeys on
            for table in tables + ["devices", "accounts"]:
                db.execute(f"DELETE FROM {table} WHERE {'id' if table == 'accounts' else 'account'} = ?",  # noqa: S608
                           (account,))
        return True

    def sign_in(
        self, name: str, password: str, totp_code: str, device: crypto.PublicKeys, device_name: str, kind: str,
        address: str,
    ) -> tuple[str, Device, Tokens]:
        """Password and TOTP sign-in. A device the account doesn't know is added as pending; it can't read any vault
        until an approved device approves it. Raises SignInError, the same one whatever was wrong."""
        now = self._clock()
        name = name.strip().lower()
        recent = self._row(
            "SELECT COUNT(*) FROM signins WHERE address = ? AND ok = 0 AND at > ?", (address, now - ADDRESS_WINDOW)
        )[0]
        row = self._row(
            "SELECT id, password, totp, totp_last, failures, locked_until FROM accounts WHERE name = ?", (name,)
        )
        # The hash runs even when the account doesn't exist or is locked, so the time taken doesn't tell either.
        good = passwords.verify_password(password, row[1] if row else None, self._pepper)
        if row is None or recent >= ADDRESS_LIMIT or row[5] > now or not good:
            self._failed(row[0] if row else None, device.device_id, address, now)
            raise SignInError()
        account = row[0]
        secret = crypto.decrypt(self._totp_key, row[2], "totp", aad=account.encode())
        step = passwords.check_totp(secret, totp_code, last_step=row[3], now=now)
        if step is None:
            self._failed(account, device.device_id, address, now)
            raise SignInError()
        rehash = passwords.hash_password(password, self._pepper) if passwords.needs_rehash(row[1]) else None
        try:
            return self._signed_in(account, step, rehash, device, device_name, kind, address, now)
        except _Replayed:
            self._failed(account, device.device_id, address, now)
            raise SignInError() from None
        except _ForeignDevice:
            # A device key belongs to one account for good; a revoked one has to make new keys.
            with self._tx() as db:
                self._log(db, now, account, device.device_id, "password", False, address)
            raise SignInError("This device's keys can't be used for this account. Reset the device's keys.") from None

    def _signed_in(self, account, step, rehash, device: crypto.PublicKeys, device_name, kind, address, now):
        with self._tx() as db:
            # The step check runs again inside the transaction, so two sign-ins with one code can't both pass.
            if db.execute("SELECT totp_last FROM accounts WHERE id = ?", (account,)).fetchone()[0] >= step:
                raise _Replayed
            db.execute(
                "UPDATE accounts SET totp_last = ?, failures = 0, locked_until = 0, password = COALESCE(?, password)"
                " WHERE id = ?",
                (step, rehash, account),
            )
            return self._admit(db, account, device, device_name, kind, address, now, "password")

    def _admit(self, db, account, device, device_name, kind, address, now, method):
        """Both strong sign-in methods enter here, inside the transaction that accepted the factor."""
        known = db.execute("SELECT account, state, sign, box FROM devices WHERE id = ?", (device.device_id,)).fetchone()
        if known is None:
            self._insert_device(db, account, device, device_name, kind, "pending", None, now)
        elif known[0] != account or known[1] == "revoked" or known[2:] != (device.sign, device.box):
            raise _ForeignDevice
        db.execute("UPDATE devices SET last_seen = ? WHERE id = ?", (now, device.device_id))
        tokens = self._issue(db, account, device.device_id, secrets.token_hex(16), now)
        self._log(db, now, account, device.device_id, method, True, address)
        return account, self._device(device.device_id), tokens

    def _failed(self, account: str | None, device: str, address: str, now: float, method: str = "password") -> None:
        with self._tx() as db:
            if account is not None:
                failures = db.execute("SELECT failures FROM accounts WHERE id = ?", (account,)).fetchone()[0] + 1
                locked = 0.0
                if failures >= LOCK_AFTER:
                    locked = now + min(LOCK_MAX, LOCK_FIRST * 2 ** min(10, failures - LOCK_AFTER))
                db.execute(
                    "UPDATE accounts SET failures = ?, locked_until = MAX(locked_until, ?) WHERE id = ?",
                    (failures, locked, account),
                )
            self._log(db, now, account, device, method, False, address)

    def sign_ins(self, account: str, limit: int = 50) -> list[SignIn]:
        """The account's sign-ins, newest first, failed ones included: the app shows them."""
        rows = self._rows(
            "SELECT at, device, method, ok, address FROM signins WHERE account = ? ORDER BY at DESC, rowid DESC LIMIT ?",
            (account, limit),
        )
        return [SignIn(r[0], r[1], r[2], bool(r[3]), r[4]) for r in rows]

    def _log(self, db, now: float, account: str | None, device: str | None, method: str, ok: bool, address: str):
        db.execute(
            "INSERT INTO signins (at, account, device, method, ok, address) VALUES (?, ?, ?, ?, ?, ?)",
            (now, account, device, method, int(ok), address[:64]),
        )

    # Tokens -----------------------------------------------------------------------------------------------------

    def _issue(self, db, account: str, device: str, family: str, now: float) -> Tokens:
        access = "alice_at_" + secrets.token_urlsafe(32)
        refresh = "alice_rt_" + secrets.token_urlsafe(32)
        rows = [
            (_hash_token(access), "access", account, device, family, now + ACCESS_TTL),
            (_hash_token(refresh), "refresh", account, device, family, now + REFRESH_TTL),
        ]
        db.executemany("INSERT INTO tokens (hash, kind, account, device, family, expires) VALUES (?, ?, ?, ?, ?, ?)", rows)
        db.execute("DELETE FROM tokens WHERE expires < ?", (now,))
        return Tokens(access, refresh, now + ACCESS_TTL, now + REFRESH_TTL)

    def check_access(self, token: str) -> tuple[str, str] | None:
        """(account, device) for a live access token of a device that isn't revoked, else None."""
        row = self._row(
            "SELECT t.account, t.device FROM tokens t JOIN devices d ON d.id = t.device"
            " WHERE t.hash = ? AND t.kind = 'access' AND t.expires > ? AND d.state != 'revoked'",
            (_hash_token(token), self._clock()),
        )
        return (row[0], row[1]) if row else None

    @staticmethod
    def refresh_message(token: str) -> bytes:
        return _hash_token(token)

    def refresh(self, token: str, device: str, proof: bytes) -> Tokens:
        """New tokens for a refresh token, which is used up. proof is the device's signature ("token-refresh") over
        refresh_message(token): without the device's key the token is worthless. A refresh token that comes back
        after it was used means it was copied, so every token of its family ends."""
        now = self._clock()
        with self._tx() as db:
            row = db.execute(
                "SELECT t.account, t.device, t.family, t.expires, t.used, d.state, d.sign, d.box FROM tokens t"
                " JOIN devices d ON d.id = t.device WHERE t.hash = ? AND t.kind = 'refresh'",
                (_hash_token(token),),
            ).fetchone()
            if row is None or row[1] != device or row[5] == "revoked" or row[3] <= now:
                raise AccountError("Sign in again.")
            try:
                crypto.verify(crypto.PublicKeys(row[6], row[7]), "token-refresh", _hash_token(token), proof)
            except crypto.CryptoError:
                raise AccountError("Sign in again.") from None
            if row[4]:
                db.execute("DELETE FROM tokens WHERE family = ?", (row[2],))
                self._log(db, now, row[0], device, "refresh-reuse", False, "")
                raise _Refuse(AccountError("Sign in again."))
            db.execute("UPDATE tokens SET used = 1 WHERE hash = ?", (_hash_token(token),))
            db.execute("DELETE FROM tokens WHERE family = ? AND kind = 'access'", (row[2],))
            db.execute("UPDATE devices SET last_seen = ? WHERE id = ?", (now, device))
            return self._issue(db, row[0], device, row[2], now)

    def sign_out(self, device: str) -> None:
        with self._tx() as db:
            db.execute("DELETE FROM tokens WHERE device = ?", (device,))

    # Devices ----------------------------------------------------------------------------------------------------

    def _insert_device(self, db, account, keys: crypto.PublicKeys, name, kind, state, by, now) -> None:
        if kind not in KINDS:
            raise AccountError("Unknown kind of device.")
        name = " ".join(name.split())[:64] or kind
        db.execute(
            "INSERT INTO devices (id, account, name, kind, sign, box, state, approved_by, added, last_seen)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (keys.device_id, account, name, kind, keys.sign, keys.box, state, by, now, now),
        )

    def _device(self, device: str) -> Device:
        r = self._row(
            "SELECT id, account, name, kind, sign, box, state, approved_by, added, last_seen FROM devices WHERE id = ?",
            (device,),
        )
        if r is None:
            raise AccountError("No such device.")
        return Device(r[0], r[1], r[2], r[3], crypto.PublicKeys(r[4], r[5]), r[6], r[7], r[8], r[9])

    def device(self, account: str, device: str) -> Device | None:
        try:
            d = self._device(device)
        except AccountError:
            return None
        return d if d.account == account else None

    def devices(self, account: str) -> list[Device]:
        ids = self._rows("SELECT id FROM devices WHERE account = ? ORDER BY added", (account,))
        return [self._device(r[0]) for r in ids]

    def request_approval(self, account: str, device: str) -> str:
        """A new short code for a pending device. The new device shows it, the user types it on an approved device.
        A new request replaces the old code."""
        d = self.device(account, device)
        if d is None or d.state != "pending":
            raise AccountError("Only a device waiting for approval can ask for a code.")
        code = "".join(secrets.choice(APPROVAL_ALPHABET) for _ in range(APPROVAL_LENGTH))
        with self._tx() as db:
            db.execute(
                "INSERT OR REPLACE INTO approvals (device, account, code, expires, tries) VALUES (?, ?, ?, ?, 0)",
                (device, account, _hash_code(code), self._clock() + APPROVAL_TTL),
            )
        return code

    def approve(self, account: str, approver: str, device: str, code: str, record: object) -> Device:
        """An approved device approves a pending one. record is the approver's signed "add" entry for the pending
        device's exact keys and kind (devicelog.make), so the approver vouches for those keys on every device."""
        now = self._clock()
        with self._tx() as db:
            by = self.device(account, approver)
            new = self.device(account, device)
            if by is None or by.state != "approved" or new is None or new.state != "pending":
                raise AccountError("This approval isn't possible.")
            row = db.execute("SELECT code, expires, tries FROM approvals WHERE device = ?", (device,)).fetchone()
            if row is None or row[1] <= now or row[2] >= APPROVAL_TRIES:
                db.execute("DELETE FROM approvals WHERE device = ?", (device,))
                raise _Refuse(AccountError("The code ran out. Ask the new device for a new one."))
            if not hmac.compare_digest(row[0], _hash_code(normalize_code(code))):
                db.execute("UPDATE approvals SET tries = tries + 1 WHERE device = ?", (device,))
                raise _Refuse(AccountError("The code is wrong."))
            try:
                self._append(db, account, record, "add", device, approver, new)
            except AccountError:
                db.execute("UPDATE approvals SET tries = tries + 1 WHERE device = ?", (device,))
                raise _Refuse(AccountError("The approval signature is wrong.")) from None
            db.execute("DELETE FROM approvals WHERE device = ?", (device,))
            db.execute("UPDATE devices SET state = 'approved', approved_by = ? WHERE id = ?", (approver, device))
            self._log(db, now, account, device, "approved", True, "")
        return self._device(device)

    def revoke(self, account: str, by: str, device: str, record: object = None) -> None:
        """Remove a device for good: its tokens end at once and its keys can't come back. The vaults' keys rotate
        after this (#1054 step 3) so it can't read what comes next."""
        now = self._clock()
        with self._tx() as db:
            actor = self.device(account, by)
            target = self.device(account, device)
            if actor is None or actor.state != "approved" or target is None or target.state == "revoked":
                raise AccountError("This device can't be removed.")
            if target.state == "approved":  # a pending device was never in the log
                self._append(db, account, record, "revoke", device, by)
            db.execute("UPDATE devices SET state = 'revoked', revoked = ? WHERE id = ?", (now, device))
            db.execute("DELETE FROM tokens WHERE device = ?", (device,))
            db.execute("DELETE FROM approvals WHERE device = ?", (device,))
            db.execute("DELETE FROM vault_keys WHERE account = ? AND device = ?", (account, device))
            if target.state == "approved":
                # The removed device may have kept the keys it held: they change before anything new is written.
                db.execute("UPDATE vaults SET rotate = 1 WHERE account = ?", (account,))
            self._log(db, now, account, device, "revoked", True, "")

    # Device log (#1108) ----------------------------------------------------------------------------------------------

    def device_log(self, account: str) -> list[dict[str, str]]:
        rows = self._rows("SELECT record FROM device_log WHERE account = ? ORDER BY seq", (account,))
        return [json.loads(r[0]) for r in rows]

    def _log_state(self, db, account: str) -> dl.State:
        rows = db.execute("SELECT record FROM device_log WHERE account = ? ORDER BY seq", (account,)).fetchall()
        state = dl.State(account)
        for r in rows:
            state = dl.check(state, json.loads(r[0]))
        return state

    def _append(self, db, account: str, record: object, action: str, device: str, by: str,
                target: Device | None = None) -> None:
        """Add record to the account's device log, after checking it is the valid next entry and that it records
        exactly the change being made (action on device, by by, with target's keys and kind)."""
        state = self._log_state(db, account)
        if state.seq == 0:
            raise AccountError("The account's device log hasn't started; update ALICE on the first device.")
        try:
            new = dl.check(state, record)
            entry = json.loads(record["e"])  # type: ignore[index]
        except dl.LogError as e:
            raise AccountError(str(e)) from None
        if entry["action"] != action or entry["device"] != device or entry["by"] != by:
            raise AccountError("The device log entry is for another change.")
        if target is not None and (new.approved.get(device) != (target.keys, target.kind)):
            raise AccountError("The device log entry is for other keys.")
        db.execute("INSERT INTO device_log (account, seq, record) VALUES (?, ?, ?)",
                   (account, state.seq, json.dumps(record)))

    def start_log(self, account: str, by: str, record: object) -> None:
        """The account's first device starts the log with its signed root entry, before anything else is added."""
        d = self._approved(account, by)
        with self._tx() as db:
            if self._log_state(db, account).seq:
                raise AccountError("The device log has already started.")
            others = db.execute("SELECT COUNT(*) FROM devices WHERE account = ? AND state = 'approved' AND id != ?",
                                (account, by)).fetchone()[0]
            if others:
                raise AccountError("Only the account's only device can start the log.")
            try:
                new = dl.check(dl.State(account), record)
            except dl.LogError as e:
                raise AccountError(str(e)) from None
            if new.approved != {by: (d.keys, d.kind)}:
                raise AccountError("The root entry is for another device.")
            db.execute("INSERT INTO device_log (account, seq, record) VALUES (?, 0, ?)", (account, json.dumps(record)))

    # Vaults (#1054 step 3) --------------------------------------------------------------------------------------
    # The server only stores what devices send: wrapped keys and items it can't open (the devices vault) or opens with
    # its own key (the cloud vault). It checks who may write what and that everything is on the current generation.

    def _approved(self, account: str, device: str) -> Device:
        d = self.device(account, device)
        if d is None or d.state != "approved":
            raise AccountError("Only an approved device of the account can do this.")
        return d

    def _holders(self, db, account: str, name: str) -> set[str]:
        """Who must hold the vault's key: its approved devices, and the server for the cloud vault."""
        rows = db.execute("SELECT id, kind FROM devices WHERE account = ? AND state = 'approved'", (account,)).fetchall()
        holders = {r[0] for r in rows if vault.may_hold(name, r[1])}
        return holders | {SERVER} if name == "cloud" else holders

    def vault_generations(self, account: str) -> dict[str, tuple[int, bool]]:
        """{vault: (current generation, whether it must rotate before the next write)}."""
        rows = self._rows("SELECT vault, generation, rotate FROM vaults WHERE account = ?", (account,))
        return {r[0]: (r[1], bool(r[2])) for r in rows}

    def create_vaults(
        self, account: str, by: str, keys: dict[str, dict[str, bytes]], recovery: dict[str, bytes], verifier: bytes,
        record: object = None,
    ) -> None:
        """The account's first generation of both vaults, made by an approved device: keys[vault][device] is the
        vault key wrapped for each holder, recovery[vault] wrapped with the recovery key, verifier from
        vault.recovery_verifier."""
        self._approved(account, by)
        with self._tx() as db:
            if db.execute("SELECT 1 FROM vaults WHERE account = ?", (account,)).fetchone():
                raise AccountError("The vaults already exist.")
            self._append(db, account, record, "recovery", "", by)
            for name in vault.VAULTS:
                self._check_holders(db, account, name, keys.get(name, {}))
                if not recovery.get(name):
                    raise AccountError("Every vault needs the recovery key.")
                db.execute("INSERT INTO vaults (account, vault, generation, recovery) VALUES (?, ?, 1, ?)",
                           (account, name, recovery[name]))
                self._put_keys(db, account, name, 1, keys[name])
            self._set_verifier(db, account, verifier)

    def _check_holders(self, db, account: str, name: str, wrapped: dict[str, bytes]) -> None:
        if set(wrapped) != self._holders(db, account, name):
            raise AccountError(f"The {name} vault key must be wrapped for exactly the devices that may hold it.")

    def _put_keys(self, db, account: str, name: str, generation: int, wrapped: dict[str, bytes]) -> None:
        db.executemany(
            "INSERT OR REPLACE INTO vault_keys (account, vault, generation, device, wrapped) VALUES (?, ?, ?, ?, ?)",
            [(account, name, generation, d, w) for d, w in wrapped.items()],
        )

    def _set_verifier(self, db, account: str, verifier: bytes) -> None:
        if len(verifier) != 32:
            raise AccountError("Bad recovery verifier.")
        db.execute("INSERT OR REPLACE INTO recovery (account, verifier) VALUES (?, ?)",
                   (account, hashlib.sha256(verifier).digest()))

    def add_vault_keys(self, account: str, by: str, device: str, wrapped: dict[str, bytes]) -> None:
        """An approved device gives another approved device (usually one it just approved) the current vault keys."""
        self._approved(account, by)
        target = self._approved(account, device)
        with self._tx() as db:
            current = self.vault_generations(account)
            for name, blob in wrapped.items():
                if name not in current or not vault.may_hold(name, target.kind):
                    raise AccountError("That device can't hold this vault.")
                self._put_keys(db, account, name, current[name][0], {device: blob})

    def vault_keys(self, account: str, device: str) -> dict[str, tuple[int, bytes]]:
        """{vault: (generation, wrapped key)} for a device at the current generations; nothing for a pending one."""
        if device != SERVER:
            d = self.device(account, device)
            if d is None or d.state != "approved":
                return {}
        rows = self._rows(
            "SELECT k.vault, k.generation, k.wrapped FROM vault_keys k JOIN vaults v"
            " ON v.account = k.account AND v.vault = k.vault AND v.generation = k.generation"
            " WHERE k.account = ? AND k.device = ?",
            (account, device),
        )
        return {r[0]: (r[1], r[2]) for r in rows}

    def put_item(self, account: str, by: str, name: str, item: str, data: bytes, expect: str | None = None) -> None:
        """Store an item sealed by a device (or by the server, in the cloud vault only). expect: see _check_expect."""
        vault.check_name(item)
        if by == SERVER:
            if name != "cloud":
                raise AccountError("The server never writes the devices vault.")
        elif not vault.may_hold(name, self._approved(account, by).kind):
            raise AccountError("That device can't write this vault.")
        if len(data) > vault.MAX_ITEM + 64:
            raise AccountError("The item is too large.")
        with self._tx() as db:
            row = db.execute("SELECT generation, rotate FROM vaults WHERE account = ? AND vault = ?",
                             (account, name)).fetchone()
            if row is None:
                raise AccountError("The vault doesn't exist yet.")
            if row[1]:
                raise AccountError("The vault's key has to change first: a device was removed.")
            if vault.item_generation(data) != row[0]:
                raise AccountError("The item is sealed with an old key.")
            _check_expect(db, account, name, item, expect)
            # Counted inside the write's transaction, so two writes at once can't both pass the last free place. The
            # item this one replaces doesn't count: rewriting an item never needs more room than the difference.
            items, size = db.execute(
                "SELECT COUNT(*), COALESCE(SUM(length(data)), 0) FROM vault_items WHERE account = ?"
                " AND NOT (vault = ? AND name = ?)", (account, name, item)).fetchone()
            if items + 1 > self.limits.vault_max_items or size + len(data) > self.limits.vault_max_bytes:
                raise QuotaError("The account's vaults are full; delete something from them first.")
            db.execute(
                "INSERT OR REPLACE INTO vault_items (account, vault, name, data, updated, by) VALUES (?, ?, ?, ?, ?, ?)",
                (account, name, item, data, self._clock(), by),
            )

    def collect_orphan_parts(self, older_than: float = ORPHAN_PART_AGE) -> int:
        """Delete the parts of multi-part items (alice/sync/items.py: "<name>~<ver>.<i>", stored before their head
        "<name>") whose head isn't in the vault and that were written more than older_than seconds ago: a write that
        broke off before its head leaves them, and no device would ever delete them. A part whose head names another
        version is left to the device: the server can't open a head of the devices vault, and the next write of that
        value deletes it. Every account, both vaults. Returns how many were deleted."""
        with self._tx() as db:
            gone = db.execute(
                "DELETE FROM vault_items WHERE instr(name, '~') > 1 AND updated < ? AND NOT EXISTS ("
                "SELECT 1 FROM vault_items h WHERE h.account = vault_items.account AND h.vault = vault_items.vault"
                " AND h.name = substr(vault_items.name, 1, instr(vault_items.name, '~') - 1))",
                (self._clock() - older_than,))
            return gone.rowcount

    def items(self, account: str, name: str, names: Iterable[str] | None = None) -> dict[str, bytes]:
        """The vault's sealed items; only those in names when it's given (a missing one is just absent)."""
        if names is None:
            rows = self._rows("SELECT name, data FROM vault_items WHERE account = ? AND vault = ?",
                              (account, name))
            return {r[0]: r[1] for r in rows}
        wanted = list(dict.fromkeys(str(n) for n in names))
        found: dict[str, bytes] = {}
        for i in range(0, len(wanted), 200):  # well under SQLite's limit on parameters
            part = wanted[i:i + 200]
            rows = self._rows("SELECT name, data FROM vault_items WHERE account = ? AND vault = ? AND name IN ("
                              + ", ".join("?" * len(part)) + ")", (account, name, *part))
            found.update({r[0]: r[1] for r in rows})
        return found

    def item_index(self, account: str, name: str) -> dict[str, tuple[int, float, str]]:
        """What the vault holds, without the items: {item: (sealed size, updated, by device)}."""
        rows = self._rows("SELECT name, length(data), updated, by FROM vault_items WHERE account = ? AND vault = ?",
                          (account, name))
        return {r[0]: (int(r[1] or 0), float(r[2] or 0), str(r[3] or "")) for r in rows}

    def delete_item(self, account: str, by: str, name: str, item: str, expect: str | None = None) -> None:
        if by != SERVER:
            if not vault.may_hold(name, self._approved(account, by).kind):
                raise AccountError("That device can't write this vault.")
        elif name != "cloud":
            raise AccountError("The server never writes the devices vault.")
        with self._tx() as db:
            _check_expect(db, account, name, item, expect)
            db.execute("DELETE FROM vault_items WHERE account = ? AND vault = ? AND name = ?", (account, name, item))

    def rotate(
        self, account: str, by: str, name: str, generation: int, keys: dict[str, bytes], items: dict[str, bytes],
        recovery: bytes,
    ) -> None:
        """Move a vault to its next generation in one step: the new key for every holder, every item sealed again
        with it, and the new key wrapped with the recovery key. Any approved device that may hold the vault can do
        it; the server can do it for the cloud vault."""
        if by != SERVER:
            if not vault.may_hold(name, self._approved(account, by).kind):
                raise AccountError("That device can't hold this vault.")
        elif name != "cloud":
            raise AccountError("The server never holds the devices vault.")
        with self._tx() as db:
            row = db.execute("SELECT generation FROM vaults WHERE account = ? AND vault = ?",
                             (account, name)).fetchone()
            if row is None or generation != row[0] + 1:
                raise AccountError("The vault changed meanwhile; load it again.")
            self._check_holders(db, account, name, keys)
            stored = {r[0] for r in db.execute("SELECT name FROM vault_items WHERE account = ? AND vault = ?",
                                               (account, name))}
            if set(items) != stored or any(vault.item_generation(d) != generation for d in items.values()):
                raise AccountError("Every item has to be sealed again with the new key.")
            self._put_keys(db, account, name, generation, keys)
            db.execute("DELETE FROM vault_keys WHERE account = ? AND vault = ? AND generation < ?",
                       (account, name, generation))
            db.executemany("UPDATE vault_items SET data = ?, updated = ?, by = ? WHERE account = ? AND vault = ?"
                           " AND name = ?", [(d, self._clock(), by, account, name, i) for i, d in items.items()])
            db.execute("UPDATE vaults SET generation = ?, rotate = 0, recovery = ? WHERE account = ? AND vault = ?",
                       (generation, recovery, account, name))

    def recovery_keys(self, account: str, device: str, verifier: bytes,
                      record: object = None) -> dict[str, tuple[int, bytes]]:
        """For a pending device whose user has the recovery code: the vault keys wrapped with the recovery key, and
        the device is approved (by "recovery"), so it can wrap the keys for itself with add_vault_keys. record is
        the device's "add" entry signed with the recovery code's own keys. A wrong verifier counts like a wrong
        approval code."""
        now = self._clock()
        with self._tx() as db:
            d = self.device(account, device)
            if d is None or d.state != "pending":
                raise AccountError("Only a device waiting for approval can use the recovery key.")
            row = db.execute("SELECT verifier FROM recovery WHERE account = ?", (account,)).fetchone()
            tries = db.execute("SELECT COUNT(*) FROM signins WHERE account = ? AND method = 'recovery' AND ok = 0"
                               " AND at > ?", (account, now - 24 * 3600)).fetchone()[0]
            if row is None or tries >= APPROVAL_TRIES:
                raise AccountError("The recovery key can't be used now. Try again tomorrow.")
            if not hmac.compare_digest(row[0], hashlib.sha256(verifier).digest()):
                self._log(db, now, account, device, "recovery", False, "")
                raise _Refuse(AccountError("The recovery key is wrong."))
            try:
                self._append(db, account, record, "add", device, dl.RECOVERY, d)
            except AccountError:
                self._log(db, now, account, device, "recovery", False, "")
                raise _Refuse(AccountError("The recovery key is wrong.")) from None
            db.execute("UPDATE devices SET state = 'approved', approved_by = 'recovery' WHERE id = ?", (device,))
            self._log(db, now, account, device, "recovery", True, "")
            rows = db.execute("SELECT vault, generation, recovery FROM vaults WHERE account = ?", (account,)).fetchall()
        return {r[0]: (r[1], r[2]) for r in rows if vault.may_hold(r[0], d.kind)}

    def replace_recovery(self, account: str, by: str, recovery: dict[str, bytes], verifier: bytes,
                         record: object = None) -> None:
        """A new recovery key, made on an approved device: every vault's current key wrapped with it, and record, the
        device's signed "recovery" entry with the keys derived from the new code."""
        self._approved(account, by)
        with self._tx() as db:
            self._append(db, account, record, "recovery", "", by)
            current = {r[0] for r in db.execute("SELECT vault FROM vaults WHERE account = ?", (account,))}
            if set(recovery) != current:
                raise AccountError("Every vault needs the new recovery key.")
            db.executemany("UPDATE vaults SET recovery = ? WHERE account = ? AND vault = ?",
                           [(w, account, n) for n, w in recovery.items()])
            self._set_verifier(db, account, verifier)


class _Transaction:
    def __init__(self, db: sqlite3.Connection, lock: threading.RLock):
        self._db, self._lock = db, lock

    def __enter__(self) -> sqlite3.Connection:
        self._lock.acquire()
        self._db.execute("BEGIN IMMEDIATE")
        return self._db

    def __exit__(self, kind, value, tb) -> None:
        keep = kind is None or isinstance(value, _Refuse)
        try:
            self._db.execute("COMMIT" if keep else "ROLLBACK")
        finally:
            self._lock.release()
        if isinstance(value, _Refuse):
            raise value.error from None


class _Refuse(Exception):
    """Raised inside a transaction to refuse a request but keep what the transaction wrote (a counted try, a token
    family ended): a plain error would roll those back and let an attacker try again for free."""

    def __init__(self, error: AccountError):
        super().__init__(str(error))
        self.error = error
