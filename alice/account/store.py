"""The server's account database (#1054 step 2): accounts, devices, tokens, device approvals and the sign-in log.

Only the server uses this. Everything secret is kept so that a copy of the database alone is of no use:

* passwords are Argon2id hashes with a pepper that is not in the database;
* TOTP secrets are encrypted with a key that is not in the database (both come from the server's secret);
* access and refresh tokens are stored as SHA-256 hashes; a refresh token is bound to its device's key, so a stolen
  refresh token can't be used without the device, and a refresh token that is used twice ends its whole family;
* a device signed in with a password starts as pending: an approved device of the account has to approve it with a
  short code shown on both screens and a signed entry in the account's device log (devicelog.py), which every device
  checks for itself, so the server's own word never makes a device trusted.

Wrong passwords are limited per address, and per address and name; they never keep the owner out (see _hold). A sign-in
with a proven e-mail address, a Google account or a passkey goes through admit(), like a password: whatever proved who
someone is, a device the account doesn't know stays pending.

The schema and its versions are in migrations.py."""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import shutil
import sqlite3
import threading
import time
from collections import Counter, OrderedDict
from collections.abc import Callable, Iterable
from contextlib import contextmanager
from typing import Any
from dataclasses import dataclass, fields, replace
from pathlib import Path

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from alice.account import crypto, migrations, passwords, reports, vault
from alice.account import devicelog as dl

ACCESS_TTL = 15 * 60
REFRESH_TTL = 30 * 24 * 3600
APPROVAL_TTL = 5 * 60
APPROVAL_TRIES = 5
REFRESH_MOST = 365 * 24 * 3600  # one sign-in, however often its token is refreshed, ends after this long
REFRESH_GRACE = 60  # a refresh whose answer got lost may be asked again this long, by the same device key
ADDRESS_WINDOW = 15 * 60
ADDRESS_LIMIT = 20  # wrong sign-ins from one address in the window
NAME_LIMIT = 5  # wrong passwords for one name from one address in the window
PASSWORD_STOP = 100  # wrong passwords in a row, from anywhere, before the password alone stops working (NIST 800-63B)
STOPPED_TRIES = 3  # tries a day that one network still gets after that, so the stop isn't for ever
STOPPED_TRIES_ALL = 20  # ... and all networks together
SIGNINS_KEPT = 90 * 24 * 3600
STRONG = ("password", "passkey", "email", "google", "sign-up", "recovery", "backup-code")  # counts as having just proven who you are
NO_PASSWORD = "none"  # accounts.password of an account made with e-mail, Google or a passkey: no password matches it
IDENTITIES = ("email", "google")
MAX_IDENTITIES = 8
RESET_WAIT = 7 * 24 * 3600  # an account whose owner lost every device and the recovery code starts over after this
MAX_DEVICES = 20  # approved devices of one account
MAX_WAITING = 10  # devices waiting for approval; one more takes the place of the one that was away longest
WAITING_KEPT = 30 * 24 * 3600  # a device that waits and never comes back is forgotten after this
UNUSED_KEPT = 7 * 24 * 3600  # so is an account nobody finished setting up
MAX_LOG = 1000  # entries of one account's device log; removing a device still works up to twice as many
LOG_WRITES = 30  # device log entries one account may add in an hour
MAX_WRAPPED = 1024  # bytes of one wrapped vault key: it holds 32
DISK_FLOOR = 1_000_000_000  # free bytes on the server's disk under which the vaults and new accounts take nothing more
DISK_AGE = 5.0  # seconds a look at the free space is used again
NAME_RE = re.compile(r"[a-z0-9][a-z0-9._-]{2,31}")
KINDS = dl.KINDS
APPROVAL_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O or 1/I to misread
FAILED_KEPT = 50  # failed passkeys and codes of one account that are written down a day
INVITATION = 7 * 24 * 3600.0  # seconds the server owner's invitation works
APPROVAL_LENGTH = 8  # 40 bits: five tries in five minutes can't guess it
ORPHAN_PART_AGE = 86400.0  # s before the parts of a multi-part item with no head are deleted (a write still going on
#                            writes its parts first and its head last, so a young headless part may be one)

SERVER = "server"  # the server's place in vault_keys: one key pair for every account, so not a row in devices


class _Replayed(Exception):
    pass


class _ForeignDevice(Exception):
    pass


class AccountError(Exception):
    """A request the store refuses; the message is safe to show to the user."""


class QuotaError(AccountError):
    """A write the account's vault limits don't allow (VaultLimits)."""


class ServerFull(QuotaError):
    def __init__(self) -> None:
        super().__init__("The server is full right now. Nothing is lost; try again later.")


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


KNOWN_DEVICE = ("This device already belongs to an ALICE account. Sign in the way you did before; you can add this way"
                " afterwards.")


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
    # The same two for an account that signed up by itself (hosts.is_limited), where they are lower: the server's owner
    # doesn't know who that is.
    new_account_vault_max_bytes: int = 256 * 1024 * 1024
    new_account_vault_max_items: int = 20_000

    def for_new_account(self) -> "VaultLimits":
        return replace(self, vault_max_bytes=min(self.vault_max_bytes, self.new_account_vault_max_bytes),
                       vault_max_items=min(self.vault_max_items, self.new_account_vault_max_items))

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


class LimitError(AccountError):
    """Too many tries from here; says nothing about any account."""

    def __init__(self, message: str = "Too many tries from here. Wait 15 minutes and try again."):
        super().__init__(message)


class FullError(AccountError):
    def __init__(self) -> None:
        super().__init__("There is no room for new accounts right now. ALICE on your computer works without one.")


class NameTaken(AccountError):
    def __init__(self) -> None:
        super().__init__("That name is taken.")


@dataclass(frozen=True)
class Identity:
    """A proven way to say who someone is, besides a password or a passkey. subject: AccountStore.subject()."""

    kind: str  # "email" or "google"
    subject: bytes
    hint: str  # what the owner is shown ("h•••@example.com"): the address itself is never stored


@dataclass(frozen=True)
class Passkey:
    id: str
    rp: str
    public_key: bytes
    sign_count: int
    transports: str
    multi_device: bool


@dataclass(frozen=True)
class Password:
    """A new account's password, already checked and hashed, and its authenticator, already proven."""

    hashed: str
    totp_secret: bytes
    totp_step: int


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


_NOBODY = Device("", "", "", "", crypto.PublicKeys(bytes(32), bytes(32)), "", None, 0.0, 0.0)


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


_HASHING = threading.BoundedSemaphore(2)  # password hashes at once, in this process
HASH_WAIT = 10.0  # seconds a sign-in waits for its turn
# The first sentence is what an app looks for: it makes new keys then and has its user sign in once more.
_KEYS_USED_UP = "This device's keys can't be used for this account. Update ALICE and sign in again: it makes new keys."


@contextmanager
def _hashing():
    """One of the few password hashes at a time: each takes 64 MiB and a core, so a flood waits here, not in memory."""
    if not _HASHING.acquire(timeout=HASH_WAIT):
        raise LimitError("The server is busy. Try again in a minute.")
    try:
        yield
    finally:
        _HASHING.release()


def check_name(name: str) -> str:
    name = name.strip().lower()
    if not NAME_RE.fullmatch(name):
        raise AccountError("The name needs 3 to 32 characters: letters, digits, dot, dash or underscore.")
    return name


def normalize_code(code: str) -> str:
    """The approval code as typed: case and spaces or dashes don't matter, and 0/1 are read as O/I."""
    return re.sub(r"[\s-]", "", code).upper().replace("0", "O").replace("1", "I")


def _invite_hash(code: str) -> bytes:
    return hashlib.sha256(b"invite\0" + normalize_code(code).encode()).digest()


class AccountStore:
    def __init__(self, path: Path, secret: bytes, clock: Callable[[], float] = time.time,
                 limits: VaultLimits | None = None):
        if len(secret) != 32:
            raise ValueError("the server secret must be 32 bytes")
        self.limits = limits or VaultLimits()
        self.limits_for: Callable[[str], VaultLimits] = lambda _account: self.limits  # serve.build(): less for some
        self._disk = (-DISK_AGE, 0)  # (when, free bytes) of the last look
        self._logs: OrderedDict[str, tuple[str, dl.State]] = OrderedDict()  # {account: (last entry, state after it)}
        self._pepper = _derive(secret, b"password-pepper")
        self._totp_key = _derive(secret, b"totp-at-rest")
        self._clock = clock
        self._lock = threading.RLock()  # one connection for every server thread: reads take it too
        self._checking: Counter[str] = Counter()  # passwords being checked now, by address and by name and address
        self._subject_key = _derive(secret, b"identity-subject")
        self.derive: Callable[[bytes], bytes] = lambda label: _derive(secret, label)  # 32 bytes for another use (push.py)
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if not path.exists():
            path.touch(mode=0o600)
        self._db = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None, timeout=30)
        for pragma in ("trusted_schema = OFF", "secure_delete = ON", "journal_mode = WAL", "synchronous = FULL",
                       "foreign_keys = ON", "wal_autocheckpoint = 1000"):
            self._db.execute("PRAGMA " + pragma)
        try:
            self.migrated_from = migrations.migrate(self._db, path)
        except BaseException:
            self._db.close()
            raise
        self._path = path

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

    def subject(self, kind: str, value: str) -> bytes:
        """How an e-mail address or a Google user is stored: a keyed hash, so neither the database nor a backup says
        whose account it is, and it can still be found when its owner comes back."""
        return hmac.new(self._subject_key, f"{kind}\0{value}".encode(), hashlib.sha256).digest()

    def new_password(self, name: str, password: str, totp_secret: bytes, totp_code: str) -> Password:
        """Check a new account's password and authenticator. The TOTP secret must already be in the user's
        authenticator: the code proves it, so nobody is locked out by a secret they never saved."""
        check_name(name)
        passwords.check_new(password, user=name.strip().lower())
        if len(totp_secret) < passwords.TOTP_SECRET_SIZE:
            raise AccountError("The authenticator secret is too short.")
        step = passwords.check_totp(totp_secret, totp_code, now=self._clock())
        if step is None:
            raise AccountError("The authenticator code is wrong; check the time on the phone and try again.")
        with _hashing():
            return Password(passwords.hash_password(password, self._pepper), totp_secret, step)

    @staticmethod
    def new_account_id() -> str:
        return "acc_" + secrets.token_hex(12)

    def create(
        self, device: crypto.PublicKeys | None, device_name: str, kind: str, address: str, *, name: str = "",
        account: str = "", password: Password | None = None, identities: Iterable[Identity] = (),
        passkey: Passkey | None = None, most: int = 0, per_hour: int = 0, per_day: int = 0, invite: bytes = b"",
    ) -> tuple[str, Tokens | None]:
        """Make an account with its first device, which is approved at once (None: made in a browser, which is no device;
        browsers.py signs it in), and the way its owner proved who they are: a password with an authenticator, an identity or a passkey. Everything in one transaction. most: the
        server's limit on accounts; per_hour: on new ones from this address; per_day: on all new ones (0: none). They
        are counted here, so that sign-ins prepared earlier can't all be finished at once. invite: the server owner's
        invitation it is made with, spent here."""
        identities = tuple(identities)
        if password is None and not identities and passkey is None:
            raise AccountError("An account needs a way to sign in.")
        account = account or self.new_account_id()
        name = check_name(name) if name else "u-" + secrets.token_hex(8)
        now = self._clock()
        with self._tx() as db:
            if (most and db.execute("SELECT COUNT(*) FROM accounts").fetchone()[0] >= most) or self.disk_full():
                raise FullError()
            if (per_hour and self.signups_from(address, now - 3600) >= per_hour) \
                    or (per_day and not self._attempt(db, "signup-all", "", per_day, 24 * 3600)):
                raise LimitError("Too many new accounts were made. Try again later.")
            if invite and not db.execute("DELETE FROM server_invites WHERE hash = ? AND ends > ?", (invite, now)).rowcount:
                raise AccountError("That invitation was already used, or it ran out.")
            if db.execute("SELECT 1 FROM accounts WHERE name = ?", (name,)).fetchone():
                raise NameTaken()
            who = device.device_id if device is not None else "web"
            known = db.execute("SELECT state FROM devices WHERE id = ?", (who,)).fetchone()
            if known is not None:
                raise AccountError(_KEYS_USED_UP if known[0] == "revoked" else KNOWN_DEVICE)
            totp = crypto.encrypt(self._totp_key, password.totp_secret, "totp", aad=account.encode()) if password else b""
            db.execute(
                "INSERT INTO accounts (id, name, password, totp, totp_last, created) VALUES (?, ?, ?, ?, ?, ?)",
                (account, name, password.hashed if password else NO_PASSWORD, totp,
                 password.totp_step if password else -1, now),
            )
            for identity in identities:
                self._add_identity(db, account, identity, now)
            if passkey is not None:
                self._add_passkey(db, account, who, passkey, now)
            tokens = None
            if device is not None:
                self._insert_device(db, account, device, device_name, kind, "approved", None, now)
                tokens = self._issue(db, account, who, secrets.token_hex(16), now)
            self._log(db, now, account, who, "sign-up", True, address)
            # For signups_from: the sign-in log goes with the account, this doesn't. Hashed, and gone with old tries.
            db.execute("INSERT INTO attempts (scope, key, at) VALUES ('new-account', ?, ?)",
                       (self._subject("new-account", address[:64]), now))
        return account, tokens

    def create_account(
        self, name: str, password: str, totp_secret: bytes, totp_code: str, device: crypto.PublicKeys, device_name: str,
        kind: str, address: str, most: int = 0,
    ) -> tuple[str, Tokens]:
        """Make an account with a password and an authenticator."""
        return self.create(device, device_name, kind, address, name=name, most=most,
                           password=self.new_password(name, password, totp_secret, totp_code))

    # The server owner's invitations: for a server that sends no mail and has no Google sign-in, so nobody can prove an
    # address there. Each makes one account with a passkey or a password.

    def make_invite(self) -> str:
        code = "".join(secrets.choice(APPROVAL_ALPHABET) for _ in range(12))  # 60 bits
        now = self._clock()
        with self._tx() as db:
            db.execute("DELETE FROM server_invites WHERE ends <= ?", (now,))
            db.execute("INSERT INTO server_invites (hash, ends) VALUES (?, ?)", (_invite_hash(code), now + INVITATION))
        return "-".join(code[i:i + 4] for i in (0, 4, 8))

    def invite(self, code: str) -> bytes:
        """The invitation a code stands for; b"" when there is none (any more)."""
        key = _invite_hash(code)
        return key if self._row("SELECT 1 FROM server_invites WHERE hash = ? AND ends > ?", (key, self._clock())) else b""

    def has_invites(self) -> bool:
        return self._row("SELECT 1 FROM server_invites WHERE ends > ? LIMIT 1", (self._clock(),)) is not None

    # Identities and passkeys ------------------------------------------------------------------------------------

    def _add_identity(self, db, account: str, identity: Identity, now: float) -> bool:
        """True when it is new to the account."""
        if identity.kind not in IDENTITIES:
            raise AccountError("Unknown way to sign in.")
        row = db.execute("SELECT account FROM identities WHERE kind = ? AND subject = ?",
                         (identity.kind, identity.subject)).fetchone()
        if row is not None and row[0] == account:
            return False
        if row is not None:
            raise AccountError("That already belongs to another ALICE account.")
        if db.execute("SELECT COUNT(*) FROM identities WHERE account = ?", (account,)).fetchone()[0] >= MAX_IDENTITIES:
            raise AccountError("Remove another way to sign in first.")
        db.execute("INSERT INTO identities (kind, subject, account, hint, added, last_used) VALUES (?, ?, ?, ?, ?, ?)",
                   (identity.kind, identity.subject, account, identity.hint[:80], now, now))
        return True

    @staticmethod
    def _add_passkey(db, account: str, device: str, key: Passkey, now: float) -> None:
        if not db.execute(
            "INSERT OR IGNORE INTO passkeys VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)",
            (key.id, key.rp, account, key.public_key, key.sign_count, key.transports, int(key.multi_device), device, now),
        ).rowcount:
            raise AccountError("That passkey is already in use.")

    def add_way(self, account: str, device: str, address: str, identities: Iterable[Identity] = (),
                passkey: Passkey | None = None) -> None:
        """Another way to sign in, for an approved device whose user has just proven who they are."""
        now = self._clock()
        with self._tx() as db:
            self._may_change_ways(db, account, device)
            for identity in identities:
                if self._add_identity(db, account, identity, now):
                    self._log(db, now, account, device, identity.kind + "-added", True, address)
            if passkey is not None:
                self._add_passkey(db, account, device, passkey, now)
                self._log(db, now, account, device, "passkey-register", True, address)

    def set_password(self, account: str, device: str, address: str, name: str, password: Password) -> None:
        """The account's password and authenticator, new or instead of the old ones, for an approved device whose user
        has just proven who they are. name: what the account is signed in to with from now on."""
        name, now = check_name(name), self._clock()
        with self._tx() as db:
            self._may_change_ways(db, account, device)
            other = db.execute("SELECT id FROM accounts WHERE name = ?", (name,)).fetchone()
            if other is not None and other[0] != account:
                raise NameTaken()
            totp = crypto.encrypt(self._totp_key, password.totp_secret, "totp", aad=account.encode())
            db.execute("UPDATE accounts SET name = ?, password = ?, totp = ?, totp_last = ?, failures = 0 WHERE id = ?",
                       (name, password.hashed, totp, password.totp_step, account))
            self._log(db, now, account, device, "password-set", True, address)

    def remove_passkey(self, account: str, device: str, key: str, address: str) -> None:
        now = self._clock()
        with self._tx() as db:
            self._may_change_ways(db, account, device)
            if not db.execute("DELETE FROM passkeys WHERE account = ? AND id = ?", (account, key)).rowcount:
                raise AccountError("No such passkey.")
            self._keeps_a_way(db, account, device)
            self._log(db, now, account, device, "passkey-remove", True, address)

    def remove_password(self, account: str, device: str, address: str) -> None:
        now = self._clock()
        with self._tx() as db:
            self._may_change_ways(db, account, device)
            db.execute("UPDATE accounts SET name = ?, password = ?, totp = x'', totp_last = -1 WHERE id = ?",
                       ("u-" + secrets.token_hex(8), NO_PASSWORD, account))
            self._keeps_a_way(db, account, device)
            self._log(db, now, account, device, "password-removed", True, address)

    def usage(self, account: str) -> dict[str, int]:
        row = self._row("SELECT COALESCE(SUM(items), 0), COALESCE(SUM(bytes), 0) FROM vaults WHERE account = ?", (account,))
        limits = self.limits_for(account)
        return {"items": row[0], "bytes": row[1], "most_items": limits.vault_max_items, "most_bytes": limits.vault_max_bytes}

    def disk_full(self) -> bool:
        """Is so little space left on the disk that every account shares that nothing more may be written?"""
        now = time.monotonic()
        if now - self._disk[0] >= DISK_AGE:
            try:
                self._disk = (now, shutil.disk_usage(self._path.parent).free)
            except OSError:
                return False
        return self._disk[1] < DISK_FLOOR

    # A new device joining by invitation -------------------------------------------------------------------------

    def join(self, account: str, inviter: str, keys: crypto.PublicKeys, name: str, kind: str,
             address: str) -> tuple[Device, Tokens]:
        """A device that scanned an approved device's code: signed in as pending, like after a password."""
        now = self._clock()
        with self._tx() as db:
            self._approved(account, inviter)
            _account, device, tokens = self._admit(db, account, keys, name, kind, address, now, "invited")
        return device, tokens

    def set_note(self, account: str, device: str, note: bytes) -> None:
        """What a pending device leaves for the device that invited it, sealed with a key the server never sees."""
        if not 1 <= len(note) <= 512:
            raise AccountError("Bad note.")
        with self._tx() as db:
            if not db.execute("UPDATE devices SET note = ? WHERE id = ? AND account = ? AND state = 'pending'",
                              (note, device, account)).rowcount:
                raise AccountError("Only a device waiting for approval can do this.")

    def notes(self, account: str) -> dict[str, bytes]:
        return {r[0]: r[1] for r in self._rows(
            "SELECT id, note FROM devices WHERE account = ? AND state = 'pending' AND note IS NOT NULL", (account,))}

    def identity_account(self, identity: Identity) -> str | None:
        row = self._row("SELECT account FROM identities WHERE kind = ? AND subject = ?", (identity.kind, identity.subject))
        return row[0] if row else None

    def ways(self, account: str) -> dict[str, Any]:
        """How the account can be signed in to, for its owner: never an address, a password or a key."""
        row = self._row("SELECT password, name FROM accounts WHERE id = ?", (account,))
        return {
            "password": bool(row) and row[0] != NO_PASSWORD, "name": row[1] if row and row[0] != NO_PASSWORD else "",
            "identities": [{"kind": k, "id": crypto.b64(s), "hint": h, "added": a} for k, s, h, a in self._rows(
                "SELECT kind, subject, hint, added FROM identities WHERE account = ? ORDER BY added", (account,))],
            "passkeys": [{"id": i, "created": c, "last_used": u, "synced": bool(m)} for i, c, u, m in self._rows(
                "SELECT id, created, last_used, multi_device FROM passkeys WHERE account = ? AND ? IN ('', rp) ORDER BY created",
                (account, self.passkeys_of))],
        }

    passkeys_of = ""  # the server's name now (passkeys.py): one made under another name opens nothing here

    def _count_ways(self, db, account: str) -> int:
        return db.execute(
            "SELECT (SELECT COUNT(*) FROM identities WHERE account = a.id) + (SELECT COUNT(*) FROM passkeys WHERE"
            " account = a.id AND ? IN ('', rp)) + (a.password != ?) FROM accounts a WHERE a.id = ?",
            (self.passkeys_of, NO_PASSWORD, account)).fetchone()[0]

    def remove_identity(self, account: str, device: str, kind: str, subject: bytes, address: str) -> None:
        now = self._clock()
        with self._tx() as db:
            self._may_change_ways(db, account, device)
            if not db.execute("DELETE FROM identities WHERE account = ? AND kind = ? AND subject = ?",
                              (account, kind, subject)).rowcount:
                raise AccountError("That isn't a way to sign in to this account.")
            if kind == "email" and not db.execute("SELECT 1 FROM identities WHERE account = ? AND kind = 'email'",
                                                  (account,)).fetchone():
                # The account belongs to its address. Without one, the same mailbox could open a second account.
                raise AccountError("Add another mail address first: the account needs one.")
            self._keeps_a_way(db, account, device)
            self._log(db, now, account, device, kind + "-removed", True, address)

    def admit(self, account: str, method: str, device: crypto.PublicKeys, device_name: str, kind: str, address: str,
              via: Identity | str | bytes | None = None, new: Iterable[Identity] = (),
              same_device: bool = False, first: bool = False) -> tuple[str, Device, Tokens]:
        """Sign a device in after something else proved who its user is (a mailed code, Google, a passkey on the
        sign-in page). A device the account doesn't know is pending, as after a password. same_device: only a device
        the account already has (proving it once more for something important). via: what the proof was (an identity, a
        passkey's id, what use_step() gave); it must still open this account now, since its owner may have removed it after
        the proof. new: identities proven together with it, which the account gets. first: the first device of an account
        that a browser made is approved at once, as the one that makes an account is."""
        now = self._clock()
        try:
            with self._tx() as db:
                if same_device and self.device(account, device.device_id) is None:
                    raise SignInError("That is another account than the one this device is signed in to.")
                self.accept_proof(db, account, device.device_id, address, via, new)
                out = self._admit(db, account, device, device_name, kind, address, now, method)
                if first and not db.execute("SELECT 1 FROM devices WHERE account = ? AND state != 'pending'", (account,)).fetchone():
                    db.execute("UPDATE devices SET state = 'approved' WHERE id = ?", (device.device_id,))
                    out = account, self._device(device.device_id), out[2]
                return out
        except _ForeignDevice:
            raise SignInError(_KEYS_USED_UP) from None

    def accept_proof(self, db, account: str, who: str, address: str, via: Identity | str | bytes | None,
                     new: Iterable[Identity] = ()) -> None:
        """Inside the transaction that signs `who` in (a device, or a browser of browsers.py): what was proven still opens
        this account, and what was proven with it is added."""
        now = self._clock()
        if not self._opens(db, account, via):
            raise SignInError("That way to sign in was removed or changed meanwhile.")
        for identity in new:
            if self._add_identity(db, account, identity, now):
                self._log(db, now, account, who, identity.kind + "-added", True, address)
        if isinstance(via, Identity):
            db.execute("UPDATE identities SET last_used = ? WHERE kind = ? AND subject = ?", (now, via.kind, via.subject))
        db.execute("UPDATE accounts SET failures = 0 WHERE id = ?", (account,))

    @staticmethod
    def _opens(db, account: str, via: Identity | str | bytes | None) -> bool:
        if isinstance(via, Identity):
            row = db.execute("SELECT account FROM identities WHERE kind = ? AND subject = ?", (via.kind, via.subject)).fetchone()
        elif isinstance(via, str):
            row = db.execute("SELECT account FROM passkeys WHERE id = ?", (via,)).fetchone()
        else:
            row = db.execute("SELECT id, password FROM accounts WHERE id = ?", (account,)).fetchone()
            if row is not None and via is not None and not hmac.compare_digest(row[1].encode(), via):
                return False
        return row is not None and row[0] == account

    def fresh(self, device: str, within: float) -> bool:
        """Did this device's user prove who they are in the last `within` seconds?"""
        marks = ",".join("?" * len(STRONG))
        row = self._row(f"SELECT 1 FROM signins WHERE device = ? AND ok = 1 AND at > ? AND method IN ({marks})",  # noqa: S608
                        (device, self._clock() - within, *STRONG))
        return row is not None

    # Tries ------------------------------------------------------------------------------------------------------

    def attempt(self, scope: str, key: str, most: int, window: float, *, count: bool = True) -> bool:
        """Count a try of `key` (an address, a name, an e-mail) and say whether it is still within `most` per window.
        The key is stored hashed. A refused try isn't counted, so asking again never makes the wait longer."""
        with self._tx() as db:
            return self._attempt(db, scope, key, most, window, count)

    def _attempt(self, db, scope: str, key: str, most: int, window: float, count: bool = True) -> bool:
        now = self._clock()
        digest = self._subject(scope, key)
        seen = db.execute("SELECT COUNT(*) FROM attempts WHERE scope = ? AND key = ? AND at > ?",
                          (scope, digest, now - window)).fetchone()[0]
        if seen >= most:
            return False
        if count:
            db.execute("INSERT INTO attempts (scope, key, at) VALUES (?, ?, ?)", (scope, digest, now))
        return True

    def _subject(self, scope: str, key: str) -> bytes:
        return hmac.new(self._subject_key, f"attempt\0{scope}\0{key}".encode(), hashlib.sha256).digest()

    def forget_attempts(self, scope: str, key: str) -> None:
        digest = self._subject(scope, key)
        with self._tx() as db:
            db.execute("DELETE FROM attempts WHERE scope = ? AND key = ?", (scope, digest))

    def tidy(self) -> None:
        """What nobody needs any more: old tries, sign-ins past their time, tokens and codes that ran out."""
        now = self._clock()
        with self._tx() as db:
            db.execute("DELETE FROM attempts WHERE at < ?", (now - 24 * 3600,))
            db.execute("DELETE FROM reports WHERE at < ?", (now - reports.KEPT_FOR,))
            db.execute("DELETE FROM signins WHERE at < ?", (now - SIGNINS_KEPT,))
            db.execute("DELETE FROM tokens WHERE expires < ?", (now,))
            db.execute("DELETE FROM approvals WHERE expires < ?", (now,))
            db.execute("DELETE FROM server_invites WHERE ends < ?", (now,))
            db.execute("DELETE FROM vault_next WHERE at < ?", (now - 24 * 3600,))
            db.execute("DELETE FROM devices WHERE state = 'pending' AND last_seen < ?", (now - WAITING_KEPT,))
        for copy in self._path.parent.glob(self._path.name + ".v*.bak"):
            try:
                if time.time() - copy.stat().st_mtime > 14 * 24 * 3600:  # the copies kept before a schema change
                    copy.unlink()
            except OSError:
                pass  # in use or already gone: the next tidy looks again

    def add_report(self, account: str, reason: str, note: str, answer: str) -> None:
        """An answer the person reported (reports.py): a few an hour, and only the newest of an account are kept."""
        with self._tx() as db:
            if not self._attempt(db, "report", account, 10, 3600.0):
                raise LimitError("Too many reports in a short time; try again later.")
            db.execute("INSERT INTO reports (account, at, reason, note, answer) VALUES (?, ?, ?, ?, ?)",
                       (account, self._clock(), reason, note, answer))
            db.execute("DELETE FROM reports WHERE account = ? AND id NOT IN"
                       " (SELECT id FROM reports WHERE account = ? ORDER BY id DESC LIMIT ?)",
                       (account, account, reports.KEPT_EACH))

    def reports(self) -> list[tuple[str, float, str, str, str]]:
        """(account, at, reason, note, answer) of every report kept, oldest first."""
        with self._lock:
            return [tuple(r) for r in self._rows("SELECT account, at, reason, note, answer FROM reports ORDER BY id")]

    def account_id(self, name: str) -> str | None:
        row = self._row("SELECT id FROM accounts WHERE name = ?", (name.strip().lower(),))
        return row[0] if row else None

    def account_name(self, account: str) -> str | None:
        row = self._row("SELECT name FROM accounts WHERE id = ?", (account,))
        return row[0] if row else None

    def exists(self, account: str) -> bool:
        return self._row("SELECT 1 FROM accounts WHERE id = ?", (account,)) is not None

    def account_count(self) -> int:
        return int(self._row("SELECT COUNT(*) FROM accounts")[0])

    def signups_from(self, address: str, since: float) -> int:
        """Accounts made from this address since then, the deleted ones too. Kept in the database, so the limit on new
        accounts holds across restarts of the account server (#1271)."""
        row = self._row("SELECT COUNT(*) FROM attempts WHERE scope = 'new-account' AND key = ? AND at > ?",
                        (self._subject("new-account", address[:64]), since))
        return int(row[0])

    def unused_accounts(self) -> list[str]:
        """Accounts nobody finished setting up: no vaults were ever made, and no device came back for UNUSED_KEPT.
        Without this, sign-ups that go no further would use up the server's places for good."""
        before = self._clock() - UNUSED_KEPT
        return [r[0] for r in self._rows(
            "SELECT id FROM accounts a WHERE created < ? AND NOT EXISTS (SELECT 1 FROM vaults WHERE account = a.id)"
            " AND NOT EXISTS (SELECT 1 FROM devices WHERE account = a.id AND last_seen >= ?)", (before, before))]

    def remove_account(self, account: str) -> bool:
        """Delete every row of the account: its devices and their tokens, the vaults and their items, the device log,
        the recovery key, its sign-ins (they hold addresses) and its passkeys. Returns False when there was no such
        account. Its folder, core and workspace are alice/cloud.py remove_account's to end."""
        with self._tx() as db:  # every other table's rows go with it (ON DELETE CASCADE, migrations.py)
            if not db.execute("DELETE FROM accounts WHERE id = ?", (account,)).rowcount:
                return False
        with self._lock:  # secure_delete overwrote the rows; this empties the write-ahead log they also passed through
            self._db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
        return True

    # Starting over ----------------------------------------------------------------------------------------------

    def _reset_ends(self, db, account: str, device: str) -> tuple[float, float, float] | None:
        """(when the device may start over, when it asked, when it began to), or None when it didn't ask. The wait counts
        from the last time any approved device or browser of the account was used, also one signed out since: one in use says
        its owner has it, so nothing was lost."""
        row = db.execute("SELECT at, started FROM resets WHERE account = ? AND device = ?", (account, device)).fetchone()
        if row is None:
            return None
        seen = db.execute("SELECT MAX(at) FROM (SELECT last_seen AS at FROM devices WHERE account = ? AND state = 'approved'"
                          " UNION ALL SELECT used FROM browsers WHERE account = ? UNION ALL SELECT used FROM web_access WHERE account = ?)",
                          (account, account, account)).fetchone()[0]
        return max(row[0], seen or 0.0) + RESET_WAIT, row[0], row[1]

    def ask_reset(self, account: str, device: str) -> float:
        """A signed-in but pending device says its user lost every device and the recovery code. Returns when the
        account may start over: until then any approved device can stop it, and using one puts it off, so a stolen
        mailbox alone can't wipe an account whose owner is still there."""
        now = self._clock()
        with self._tx() as db:
            d = self.device(account, device)
            if d is None or d.state != "pending":
                raise AccountError("Only a device waiting for approval can ask to start over.")
            if db.execute("INSERT OR IGNORE INTO resets (account, device, at) VALUES (?, ?, ?)",
                          (account, device, now)).rowcount:
                self._log(db, now, account, device, "start-over-asked", True, "")
            return self._reset_ends(db, account, device)[0]  # type: ignore[index]

    def reset_asked(self, account: str, device: str = "") -> tuple[str, float] | None:
        """(the device that asked, when the account may start over), or None: device's own request when it has one, else
        the one that comes first."""
        with self._lock:
            asked = [r[0] for r in self._rows("SELECT device FROM resets WHERE account = ? ORDER BY at", (account,))]
            if not asked:
                return None
            who = device if device in asked else asked[0]
            ends = self._reset_ends(self._db, account, who)
        return (who, ends[0]) if ends else None

    def stop_reset(self, account: str, device: str) -> None:
        """An approved device stops every request to start over; a device that waits takes back its own."""
        now = self._clock()
        with self._tx() as db:
            d = self.device(account, device)
            if d is None or d.state == "revoked" or db.execute(
                    "SELECT 1 FROM resets WHERE account = ? AND started > 0", (account,)).fetchone():
                raise AccountError("There is nothing to stop.")
            if not (db.execute("DELETE FROM resets WHERE account = ?", (account,)) if d.state == "approved" else
                    db.execute("DELETE FROM resets WHERE account = ? AND device = ?", (account, device))).rowcount:
                raise AccountError("There is nothing to stop.")
            self._log(db, now, account, device, "start-over-stopped", True, "")

    def stop_resets(self, account: str, browser: str) -> None:
        """A signed-in browser stops every request to start over, as an approved device does: its owner is there."""
        now = self._clock()
        with self._tx() as db:
            if db.execute("SELECT 1 FROM resets WHERE account = ? AND started > 0", (account,)).fetchone() \
                    or not db.execute("DELETE FROM resets WHERE account = ?", (account,)).rowcount:
                raise AccountError("There is nothing to stop.")
            self._log(db, now, account, browser, "start-over-stopped", True, "")

    def begin_start_over(self, account: str, device: str) -> None:
        """The first half of starting over, once the wait is over: from here it can't be stopped any more and every other
        device is signed out. The caller then deletes what the account keeps outside this database, and only after that
        calls start_over(): whoever starts over never gets to see what the account held. Asked again after something
        went wrong in between, it goes on."""
        now = self._clock()
        with self._tx() as db:
            d = self.device(account, device)
            if d is None or d.state != "pending":
                raise AccountError("Only a device waiting for approval can ask to start over.")
            found = self._reset_ends(db, account, device)
            if found is None or (not found[2] and found[0] > now):
                if found is not None and found[1] + RESET_WAIT <= now:
                    raise AccountError("One of your devices used this account after you asked, so the wait began again."
                                       " Approve this device there.")
                raise AccountError("It isn't time to start over yet.")
            other = db.execute("SELECT 1 FROM resets WHERE account = ? AND started > 0 AND device != ?",
                               (account, device)).fetchone()
            if other:
                raise AccountError("Another device is starting this account over right now.")
            db.execute("UPDATE resets SET started = ? WHERE account = ? AND device = ?", (now, account, device))
            db.execute("DELETE FROM tokens WHERE account = ? AND device != ?", (account, device))
            db.execute("DELETE FROM browsers WHERE account = ?", (account,))

    def resets_begun(self) -> list[tuple[str, str, float]]:
        """(account, device, when) of every start over between begin_start_over() and start_over()."""
        return [tuple(r) for r in self._rows("SELECT account, device, started FROM resets WHERE started > 0")]

    def start_over(self, account: str, device: str) -> None:
        """Empty the account for the device that asked (after begin_start_over): its vaults, device log, recovery key
        sign-in history, reports
        and every other device go; how its owner signs in stays."""
        now = self._clock()
        with self._tx() as db:
            if not db.execute("SELECT 1 FROM resets r JOIN devices d ON d.id = r.device WHERE r.account = ? AND r.device = ?"
                              " AND r.started > 0 AND d.state = 'pending'", (account, device)).fetchone():
                raise AccountError("It isn't time to start over yet.")
            for table in ("resets", "vaults", "vault_keys", "vault_items", "vault_next", "recovery", "device_log",
                          "approvals"):
                db.execute(f"DELETE FROM {table} WHERE account = ?", (account,))  # noqa: S608
            db.execute("DELETE FROM reports WHERE account = ?", (account,))
            # The device's own rows stay: fresh() reads them.
            db.execute("DELETE FROM signins WHERE account = ? AND device IS NOT ?", (account, device))
            db.execute("DELETE FROM devices WHERE account = ? AND id != ?", (account, device))
            db.execute("UPDATE devices SET state = 'approved', approved_by = 'start-over' WHERE id = ?", (device,))
            self._log(db, now, account, device, "started-over", True, "")
        with self._lock:
            self._logs.pop(account, None)
            self._db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()

    def sign_in(
        self, name: str, password: str, totp_code: str, device: crypto.PublicKeys, device_name: str, kind: str,
        address: str,
    ) -> tuple[str, Device, Tokens]:
        """Password and TOTP sign-in. A device the account doesn't know is added as pending; it can't read any vault
        until an approved device approves it. Raises SignInError, the same one whatever was wrong, or LimitError when
        this address has to wait."""
        account, step, rehash = self.check_password(name, password, totp_code, device, address)
        now = self._clock()
        try:
            return self._signed_in(account, step, rehash, device, device_name, kind, address, now)
        except _Replayed:
            self._failed(account, device.device_id, address, now)
            raise SignInError() from None
        except _ForeignDevice:
            # A device key belongs to one account for good; a revoked one has to make new keys.
            with self._tx() as db:
                self._log(db, now, account, device.device_id, "password", False, address)
            raise SignInError(_KEYS_USED_UP) from None

    @contextmanager
    def _checks(self, name: str, address: str, known: bool):
        """_hold(), with the tries that are still being checked counted as wrong ones: asked all at once, they would
        otherwise pass before the first of them is written down. Such a try counts only while it is checked, so one that
        was right, or that the busy server turned away, leaves nothing behind."""
        keys = (address[:64], f"{name}\0{address}")
        with self._lock:
            self._hold(name, address, known, *(self._checking[k] for k in keys))
            self._checking.update(keys)
        try:
            yield
        finally:
            with self._lock:
                self._checking.subtract(keys)
                for k in keys:
                    if self._checking[k] <= 0:
                        del self._checking[k]

    def _hold(self, name: str, address: str, known: bool, from_address: int = 0, for_name: int = 0) -> None:
        """Stop guessing without giving anyone a way to keep the owner out. An address that was wrong too often waits,
        for every name or for this one, and is told so before any password is hashed; what it is told doesn't depend
        on whether the name exists. Tries from other addresses never count against it. Many people can share one address
        (a school, a mobile network), so a device the account already has (known) waits only for its own name.
        from_address, for_name: tries that aren't written down yet."""
        now = self._clock()
        wrong = 0 if known else self._row(
            "SELECT COUNT(*) FROM signins WHERE address = ? AND ok = 0 AND method = 'password' AND at > ?",
            (address[:64], now - ADDRESS_WINDOW))[0] + from_address
        if wrong >= ADDRESS_LIMIT or not self.attempt("password", f"{name}\0{address}", NAME_LIMIT - for_name, ADDRESS_WINDOW,
                                                      count=False):
            raise LimitError()

    def check_password(self, name: str, password: str, totp_code: str, device: crypto.PublicKeys | None,
                       address: str) -> tuple[str, int, str | None]:
        """(account, TOTP step, a new hash when the old one is outdated) for a right name, password and code; nothing
        is signed in yet. After PASSWORD_STOP wrong ones in a row the password works on a device the account has already
        approved, and elsewhere only for a few tries a day, until its owner signs in once: nobody can keep them out for
        good by typing wrong passwords, and guessing gets nowhere."""
        now = self._clock()
        name = name.strip().lower()
        row = self._row("SELECT id, password, totp, totp_last FROM accounts WHERE name = ?", (name,))
        who = device.device_id if device is not None else ""
        known = row is not None and device is not None and (self.device(row[0], who) or _NOBODY).state == "approved"
        with self._checks(name, address, known):
            with _hashing():
                # The hash runs even when the account doesn't exist, so the time taken doesn't tell either.
                good = passwords.verify_password(password, row[1] if row else None, self._pepper)
            step = None
            # Read again: others may have been wrong while this one waited for its turn.
            failures = self._row("SELECT failures FROM accounts WHERE id = ?", (row[0],)) if row is not None else None
            if row is not None and failures is not None and failures[0] >= PASSWORD_STOP and not known:
                good = (self.attempt("stopped", f"{row[0]}\0{address}", STOPPED_TRIES, 24 * 3600)
                        and self.attempt("stopped", row[0], STOPPED_TRIES_ALL, 24 * 3600)) and good
            if row is not None and good:
                secret = crypto.decrypt(self._totp_key, row[2], "totp", aad=row[0].encode())
                step = passwords.check_totp(secret, totp_code, last_step=row[3], now=now)
            if row is None or step is None:
                self.attempt("password", f"{name}\0{address}", NAME_LIMIT, ADDRESS_WINDOW)
                self._failed(row[0] if row else None, who, address, now)
                raise SignInError()
        self.forget_attempts("password", f"{name}\0{address}")
        rehash = None
        if passwords.needs_rehash(row[1]):
            with _hashing():
                rehash = passwords.hash_password(password, self._pepper)
        return row[0], step, rehash

    def use_step(self, account: str, step: int, rehash: str | None) -> bytes:
        """Spend a TOTP step a sign-in page's check_password() accepted; the stored hash of the password it came
        with, for admit(via=). SignInError when the step was spent, or the password changed, meanwhile."""
        with self._tx() as db:
            if not db.execute("UPDATE accounts SET totp_last = ?, failures = 0, password = COALESCE(?, password)"
                              " WHERE id = ? AND totp_last < ?", (step, rehash, account, step)).rowcount:
                raise SignInError()
            return db.execute("SELECT password FROM accounts WHERE id = ?", (account,)).fetchone()[0].encode()

    def _signed_in(self, account, step, rehash, device: crypto.PublicKeys, device_name, kind, address, now):
        with self._tx() as db:
            # The step check runs again inside the transaction, so two sign-ins with one code can't both pass.
            if db.execute("SELECT totp_last FROM accounts WHERE id = ?", (account,)).fetchone()[0] >= step:
                raise _Replayed
            db.execute(
                "UPDATE accounts SET totp_last = ?, failures = 0, password = COALESCE(?, password)"
                " WHERE id = ?",
                (step, rehash, account),
            )
            return self._admit(db, account, device, device_name, kind, address, now, "password")

    def _admit(self, db, account, device, device_name, kind, address, now, method):
        """Both strong sign-in methods enter here, inside the transaction that accepted the factor."""
        known = db.execute("SELECT account, state, sign, box FROM devices WHERE id = ?", (device.device_id,)).fetchone()
        if known is None:
            self._make_room(db, account)
            self._insert_device(db, account, device, device_name, kind, "pending", None, now)
        elif known[0] != account or known[1] == "revoked" or known[2:] != (device.sign, device.box):
            raise _ForeignDevice
        db.execute("UPDATE devices SET last_seen = ? WHERE id = ?", (now, device.device_id))
        tokens = self._issue(db, account, device.device_id, secrets.token_hex(16), now)
        self._log(db, now, account, device.device_id, method, True, address)
        return account, self._device(device.device_id), tokens

    def _failed(self, account: str | None, device: str, address: str, now: float, method: str = "password") -> None:
        with self._tx() as db:
            if account is not None and method == "password":
                db.execute("UPDATE accounts SET failures = failures + 1 WHERE id = ?", (account,))
            elif method != "password" and (account is None or db.execute(
                    "SELECT COUNT(*) FROM signins WHERE account = ? AND at > ? AND ok = 0 AND method != 'password'",
                    (account, now - 24 * 3600)).fetchone()[0] >= FAILED_KEPT):
                return  # nobody would ever read it, and a stranger could fill the disk with such rows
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

    def _issue(self, db, account: str, device: str, family: str, now: float, born: float | None = None) -> Tokens:
        access = "alice_at_" + secrets.token_urlsafe(32)
        refresh = "alice_rt_" + secrets.token_urlsafe(32)
        born = now if born is None else born
        until = min(now + REFRESH_TTL, born + REFRESH_MOST)
        rows = [
            (_hash_token(access), "access", account, device, family, min(now + ACCESS_TTL, until), born),
            (_hash_token(refresh), "refresh", account, device, family, until, born),
        ]
        db.executemany("INSERT INTO tokens (hash, kind, account, device, family, expires, born)"
                       " VALUES (?, ?, ?, ?, ?, ?, ?)", rows)
        db.execute("DELETE FROM tokens WHERE expires < ?", (now,))
        return Tokens(access, refresh, rows[0][5], until)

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
                "SELECT t.account, t.device, t.family, t.expires, t.used, d.state, d.sign, d.box, t.born FROM tokens t"
                " JOIN devices d ON d.id = t.device WHERE t.hash = ? AND t.kind = 'refresh'",
                (_hash_token(token),),
            ).fetchone()
            if row is None or row[1] != device or row[5] == "revoked" or row[3] <= now:
                raise AccountError("Sign in again.")
            try:
                crypto.verify(crypto.PublicKeys(row[6], row[7]), "token-refresh", _hash_token(token), proof)
            except crypto.CryptoError:
                raise AccountError("Sign in again.") from None
            if row[4] and now - row[4] > REFRESH_GRACE:
                db.execute("DELETE FROM tokens WHERE family = ?", (row[2],))
                self._log(db, now, row[0], device, "refresh-reuse", False, "")
                raise _Refuse(AccountError("Sign in again."))
            # Used moments ago: its answer got lost on the way, and only this device's key can ask again (the proof
            # above). The pair nobody received ends; this token's own time doesn't start again.
            db.execute("UPDATE tokens SET used = ? WHERE hash = ? AND used = 0", (int(now), _hash_token(token)))
            db.execute("DELETE FROM tokens WHERE family = ? AND (kind = 'access' OR used = 0)", (row[2],))
            db.execute("UPDATE devices SET last_seen = ? WHERE id = ?", (now, device))
            return self._issue(db, row[0], device, row[2], now, row[8])

    def sign_out(self, device: str) -> None:
        with self._tx() as db:
            db.execute("DELETE FROM tokens WHERE device = ?", (device,))

    # Devices ----------------------------------------------------------------------------------------------------

    @staticmethod
    def _make_room(db, account: str) -> None:
        """Only so many devices wait for approval: the one that was away longest goes, unless it waits to start over."""
        waiting = db.execute("SELECT id, id IN (SELECT device FROM resets WHERE account = ?) FROM devices"
                             " WHERE account = ? AND state = 'pending' ORDER BY last_seen", (account, account)).fetchall()
        if len(waiting) < MAX_WAITING:
            return
        gone = next((d for d, asked in waiting if not asked), None)
        if gone is None:
            raise AccountError("Too many devices are waiting for this account.")
        db.execute("DELETE FROM devices WHERE id = ?", (gone,))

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
            if db.execute("SELECT COUNT(*) FROM devices WHERE account = ? AND state = 'approved'",
                          (account,)).fetchone()[0] >= MAX_DEVICES:
                raise AccountError("This account has as many devices as it can. Remove one first.")
            try:
                self._append(db, account, record, "add", device, approver, new)
            except (LimitError, QuotaError):
                raise
            except AccountError:
                db.execute("UPDATE approvals SET tries = tries + 1 WHERE device = ?", (device,))
                raise _Refuse(AccountError("The approval signature is wrong.")) from None
            db.execute("DELETE FROM approvals WHERE device = ?", (device,))
            db.execute("UPDATE devices SET state = 'approved', approved_by = ? WHERE id = ?", (approver, device))
            db.execute("DELETE FROM resets WHERE account = ?", (account,))  # an approved device is there: nothing is lost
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
            db.execute("DELETE FROM resets WHERE device = ?", (device,))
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
        """The log as checked so far. What was checked before is remembered, by its last entry, so one more entry costs
        one check however long the log is: every other account waits for the database meanwhile."""
        last, state = self._logs.pop(account, ("", dl.State(account)))
        if state.seq and db.execute("SELECT record FROM device_log WHERE account = ? AND seq = ?",
                                    (account, state.seq - 1)).fetchone() != (last,):
            last, state = "", dl.State(account)  # started over, or a change that was taken back
        for (record,) in db.execute("SELECT record FROM device_log WHERE account = ? AND seq >= ? ORDER BY seq",
                                    (account, state.seq)).fetchall():
            last, state = record, dl.check(state, json.loads(record))
        if state.seq:
            self._logs[account] = (last, state)
            while len(self._logs) > 256:
                self._logs.popitem(last=False)
        return state

    def _append(self, db, account: str, record: object, action: str, device: str, by: str,
                target: Device | None = None) -> None:
        """Add record to the account's device log, after checking it is the valid next entry and that it records
        exactly the change being made (action on device, by by, with target's keys and kind)."""
        state = self._log_state(db, account)
        if state.seq == 0:
            raise AccountError("The account's device log hasn't started; update ALICE on the first device.")
        if state.seq >= (2 * MAX_LOG if action == "revoke" else MAX_LOG):
            raise QuotaError("This account's list of devices is full: it changed too many times.")
        if action != "revoke" and not self._attempt(db, "log", account, LOG_WRITES, 3600):
            raise LimitError("The account's devices changed too often. Wait an hour and try again.")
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

    def _may_change_ways(self, db, account: str, who: str) -> None:
        """An approved device of the account, or one of its browsers (browsers.py) that is signed in; whoever calls has seen
        that its user has just proven who they are."""
        if not who.startswith("web:"):
            self._approved(account, who)
        elif db.execute("SELECT 1 FROM browsers WHERE id = ? AND account = ?", (who, account)).fetchone() is None:
            raise AccountError("Sign in again.")

    def _keeps_a_way(self, db, account: str, who: str) -> None:
        """After one was removed. A browser is let in with a second step (second.py), so it also leaves one of those."""
        if self._count_ways(db, account) < 1:
            raise AccountError("Add another way to sign in first: this is the only one.")
        if who.startswith("web:") and not db.execute(
                "SELECT (SELECT COUNT(*) FROM passkeys WHERE account = a.id AND ? IN ('', rp)) + (a.password != ?) FROM accounts a WHERE a.id = ?",
                (self.passkeys_of, NO_PASSWORD, account)).fetchone()[0]:
            raise AccountError("Add another fingerprint or a password first: without one you can't sign in to a browser.")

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
        record: object = None, proofs: dict[str, dict[str, bytes]] | None = None,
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
                self._check_size(recovery[name])
                db.execute("INSERT INTO vaults (account, vault, generation, recovery) VALUES (?, ?, 1, ?)",
                           (account, name, recovery[name]))
                self._put_keys(db, account, name, 1, keys[name], by, (proofs or {}).get(name))
            self._set_verifier(db, account, verifier)

    def _check_holders(self, db, account: str, name: str, wrapped: dict[str, bytes]) -> None:
        if set(wrapped) != self._holders(db, account, name):
            raise AccountError(f"The {name} vault key must be wrapped for exactly the devices that may hold it.")

    @staticmethod
    def _check_size(*wrapped: bytes) -> None:
        if any(len(w) > MAX_WRAPPED for w in wrapped):  # not counted in any quota, so nothing big goes in
            raise AccountError("That isn't a wrapped vault key.")

    def _put_keys(self, db, account: str, name: str, generation: int, wrapped: dict[str, bytes], by: str,
                  proofs: dict[str, bytes] | None = None) -> None:
        """Store wrapped keys with the signature of the device that wrapped them (vault.wrap_message). The devices
        check it themselves; checking it here too only keeps a broken client from storing keys nobody will accept.
        A device from before the signatures sends none."""
        proofs = proofs or {}
        self._check_size(*wrapped.values())
        signer = self.device(account, by) if by != SERVER else None
        for device, blob in wrapped.items():
            proof = proofs.get(device)
            if proof is None:
                continue
            try:
                if signer is None:
                    raise crypto.CryptoError("no signer")
                crypto.verify(signer.keys, "vault-wrap",
                              vault.wrap_message(account, name, generation, device, blob), proof)
            except crypto.CryptoError:
                raise AccountError("The signature of a vault key is wrong.") from None
        db.executemany(
            "INSERT OR REPLACE INTO vault_keys (account, vault, generation, device, wrapped, by, proof)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            [(account, name, generation, d, w, by, proofs.get(d)) for d, w in wrapped.items()],
        )

    def _set_verifier(self, db, account: str, verifier: bytes) -> None:
        if len(verifier) != 32:
            raise AccountError("Bad recovery verifier.")
        db.execute("INSERT OR REPLACE INTO recovery (account, verifier) VALUES (?, ?)",
                   (account, hashlib.sha256(verifier).digest()))

    def add_vault_keys(self, account: str, by: str, device: str, wrapped: dict[str, bytes],
                       proofs: dict[str, bytes] | None = None) -> None:
        """An approved device gives another approved device (usually one it just approved) the current vault keys. It may
        also send them again: that heals a device whose keys came without a signature, from before there were any. Keys
        that are signed already, by a device that is still approved, stay as they are, except that a device may always
        replace its own."""
        giver = self._approved(account, by)
        target = self._approved(account, device)
        with self._tx() as db:
            current = self.vault_generations(account)
            for name, blob in wrapped.items():
                if name not in current or not vault.may_hold(name, target.kind) or not vault.may_hold(name, giver.kind):
                    raise AccountError("That device can't hold this vault.")
                if by != device and self._signed(db, account, name, current[name][0], device):
                    continue
                proof = (proofs or {}).get(name)
                self._put_keys(db, account, name, current[name][0], {device: blob}, by,
                               {device: proof} if proof is not None else None)

    def _signed(self, db, account: str, name: str, generation: int, device: str) -> bool:
        """Does device hold this key with a good signature of a device that is approved now?"""
        row = db.execute("SELECT wrapped, by, proof FROM vault_keys WHERE account = ? AND vault = ? AND generation = ?"
                         " AND device = ?", (account, name, generation, device)).fetchone()
        signer = self.device(account, row[1]) if row is not None and row[2] else None
        if signer is None or signer.state != "approved":
            return False
        try:
            crypto.verify(signer.keys, "vault-wrap", vault.wrap_message(account, name, generation, device, row[0]), row[2])
        except crypto.CryptoError:
            return False
        return True

    def vault_keys(self, account: str, device: str) -> dict[str, tuple[int, bytes]]:
        """{vault: (generation, wrapped key)} for a device at the current generations; nothing for a pending one."""
        return {n: (g, w) for n, (g, w, _by, _proof) in self.signed_vault_keys(account, device).items()}

    def signed_vault_keys(self, account: str, device: str) -> dict[str, tuple[int, bytes, str, bytes | None]]:
        """{vault: (generation, wrapped key, who wrapped it, their signature)}."""
        if device != SERVER:
            d = self.device(account, device)
            if d is None or d.state != "approved":
                return {}
        rows = self._rows(
            "SELECT k.vault, k.generation, k.wrapped, k.by, k.proof FROM vault_keys k JOIN vaults v"
            " ON v.account = k.account AND v.vault = k.vault AND v.generation = k.generation"
            " WHERE k.account = ? AND k.device = ?",
            (account, device),
        )
        return {r[0]: (r[1], r[2], r[3], r[4]) for r in rows}

    def vault_size(self, account: str, name: str) -> int:
        row = self._row("SELECT bytes FROM vaults WHERE account = ? AND vault = ?", (account, name))
        return row[0] if row else 0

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
        if self.disk_full():
            raise ServerFull()
        limits = self.limits_for(account)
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
            # The totals are kept by the vault_items triggers (migrations.py): counting every row of a big vault on each
            # write held up every other account.
            items, size = db.execute("SELECT SUM(items), SUM(bytes) FROM vaults WHERE account = ?", (account,)).fetchone()
            old = db.execute("SELECT length(data) FROM vault_items WHERE account = ? AND vault = ? AND name = ?",
                             (account, name, item)).fetchone()
            if old is not None:
                items, size = items - 1, size - old[0]
            if items + 1 > limits.vault_max_items or size + len(data) > limits.vault_max_bytes:
                raise QuotaError("The account's vaults are full; delete something from them first.")
            db.execute(
                "INSERT INTO vault_items (account, vault, name, data, updated, by) VALUES (?, ?, ?, ?, ?, ?)"
                " ON CONFLICT (account, vault, name) DO UPDATE SET data = excluded.data, updated = excluded.updated,"
                " by = excluded.by",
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

    def stage_items(self, account: str, by: str, name: str, generation: int,
                    items: dict[str, tuple[bytes, bytes]]) -> None:
        """Some items of a vault that is moving to `generation`, sealed with its new key: {item: (sealed again, SHA-256
        of the sealed item it was made from)}. They wait beside the vault until rotate(staged=True) swaps them in, so a
        vault of any size changes its key without one huge request."""
        if by == SERVER or not vault.may_hold(name, self._approved(account, by).kind):
            raise AccountError("That device can't hold this vault.")
        if self.disk_full():
            raise ServerFull()
        with self._tx() as db:
            row = db.execute("SELECT generation, rotate FROM vaults WHERE account = ? AND vault = ?",
                             (account, name)).fetchone()
            if row is None or not row[1] or generation != row[0] + 1:
                raise AccountError("The vault changed meanwhile; load it again.")
            for item, (data, base) in items.items():
                now_there = db.execute("SELECT data FROM vault_items WHERE account = ? AND vault = ? AND name = ?",
                                       (account, name, item)).fetchone()
                if now_there is None or hashlib.sha256(now_there[0]).digest() != base:
                    raise ConflictError("An item changed since it was read.")
                if vault.item_generation(data) != generation or len(data) != len(now_there[0]):
                    raise AccountError("Every item has to be sealed again with the new key.")  # same value, same length
                db.execute("INSERT OR REPLACE INTO vault_next (account, vault, name, data, by, base, at)"
                           " VALUES (?, ?, ?, ?, ?, ?, ?)", (account, name, item, data, by, base, self._clock()))

    @staticmethod
    def _staged_ready(db, account: str, by: str, name: str, generation: int) -> None:
        rows = db.execute("SELECT i.name, i.data, n.base, n.by, n.data FROM vault_items i LEFT JOIN vault_next n ON"
                          " n.account = i.account AND n.vault = i.vault AND n.name = i.name"
                          " WHERE i.account = ? AND i.vault = ?", (account, name))
        for _item, data, base, who, new in rows:
            if new is None or who != by or vault.item_generation(new) != generation \
                    or hashlib.sha256(data).digest() != base:
                raise ConflictError("Not every item has been sealed again; load the vault again.")

    def rotate(
        self, account: str, by: str, name: str, generation: int, keys: dict[str, bytes], items: dict[str, bytes],
        recovery: bytes, proofs: dict[str, bytes] | None = None, staged: bool = False,
    ) -> None:
        """Move a vault to its next generation in one step: the new key for every holder, every item sealed again
        with it, and the new key wrapped with the recovery key. Any approved device that may hold the vault can do
        it; the server can do it for the cloud vault. staged: the items came before, a few at a time (stage_items);
        items is then empty. An item written since it was staged makes the whole step fail, and nothing changes."""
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
            if staged:
                self._staged_ready(db, account, by, name, generation)
            else:
                stored = {r[0] for r in db.execute("SELECT name FROM vault_items WHERE account = ? AND vault = ?",
                                                   (account, name))}
                if set(items) != stored or any(vault.item_generation(d) != generation for d in items.values()):
                    raise AccountError("Every item has to be sealed again with the new key.")
            self._put_keys(db, account, name, generation, keys, by, proofs)
            self._check_size(recovery)
            db.execute("DELETE FROM vault_keys WHERE account = ? AND vault = ? AND generation < ?",
                       (account, name, generation))
            db.executemany("UPDATE vault_items SET data = ?, updated = ?, by = ? WHERE account = ? AND vault = ?"
                           " AND name = ?", [(d, self._clock(), by, account, name, i) for i, d in items.items()])
            if staged:
                db.execute("UPDATE vault_items SET updated = ?, by = ?, data = (SELECT n.data FROM vault_next n WHERE"
                           " n.account = vault_items.account AND n.vault = vault_items.vault AND n.name = vault_items.name)"
                           " WHERE account = ? AND vault = ?", (self._clock(), by, account, name))
            db.execute("DELETE FROM vault_next WHERE account = ? AND vault = ?", (account, name))
            db.execute("UPDATE vaults SET generation = ?, rotate = 0, recovery = ? WHERE account = ? AND vault = ?",
                       (generation, recovery, account, name))

    def recovery_keys(self, account: str, device: str, verifier: bytes,
                      record: object = None) -> dict[str, tuple[int, bytes]]:
        """For a pending device whose user has the recovery code: the vault keys wrapped with the recovery key, and
        the device is approved (by "recovery"), so it can wrap the keys for itself with add_vault_keys. record is
        the device's "add" entry signed with the recovery code's own keys. A wrong verifier counts like a wrong
        approval code. MAX_DEVICES doesn't apply: whoever lost every device can remove one only from a device that
        this lets in."""
        now = self._clock()
        with self._tx() as db:
            d = self.device(account, device)
            if d is None or d.state != "pending":
                raise AccountError("Only a device waiting for approval can use the recovery key.")
            row = db.execute("SELECT verifier FROM recovery WHERE account = ?", (account,)).fetchone()
            # Per device: another one that waits, a thief's, can't use up the owner's tries. The code is random and far
            # too long to guess, from however many devices.
            tries = db.execute("SELECT COUNT(*) FROM signins WHERE account = ? AND device = ? AND method = 'recovery'"
                               " AND ok = 0 AND at > ?", (account, device, now - 24 * 3600)).fetchone()[0]
            if row is None or tries >= APPROVAL_TRIES:
                raise AccountError("The recovery key can't be used now. Try again tomorrow.")
            if not hmac.compare_digest(row[0], hashlib.sha256(verifier).digest()):
                self._log(db, now, account, device, "recovery", False, "")
                raise _Refuse(AccountError("The recovery key is wrong."))
            try:
                self._append(db, account, record, "add", device, dl.RECOVERY, d)
            except (LimitError, QuotaError):
                raise
            except AccountError:
                self._log(db, now, account, device, "recovery", False, "")
                raise _Refuse(AccountError("The recovery key is wrong.")) from None
            db.execute("UPDATE devices SET state = 'approved', approved_by = 'recovery' WHERE id = ?", (device,))
            db.execute("DELETE FROM resets WHERE account = ?", (account,))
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
            self._check_size(*recovery.values())
            db.executemany("UPDATE vaults SET recovery = ? WHERE account = ? AND vault = ?",
                           [(w, account, n) for n, w in recovery.items()])
            self._set_verifier(db, account, verifier)


class _Transaction:
    def __init__(self, db: sqlite3.Connection, lock: threading.RLock):
        self._db, self._lock = db, lock

    def __enter__(self) -> sqlite3.Connection:
        self._lock.acquire()
        try:
            self._db.execute("BEGIN IMMEDIATE")
        except BaseException:  # the database is busy or closed: __exit__ never runs, and the lock must not stay taken
            self._lock.release()
            raise
        return self._db

    def __exit__(self, kind, value, tb) -> None:
        keep = kind is None or isinstance(value, _Refuse)
        try:
            self._db.execute("COMMIT" if keep else "ROLLBACK")
        except sqlite3.Error:
            if self._db.in_transaction:  # a full disk, say: an open transaction would refuse every later one
                self._db.execute("ROLLBACK")
            raise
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
