"""Passwords and second factors of the ALICE account (#1054), as the server keeps and checks them.

Passwords: Argon2id (64 MiB, 3 passes, 4 lanes) with a random salt and a server pepper, stored in the usual PHC
string form. The pepper comes from the server's key file, not from the database, so a stolen database alone can't be
used to guess passwords offline. A password is never kept or logged; checking one always runs Argon2id once, also for
an account that doesn't exist, so the time taken doesn't tell which accounts exist.

Second factor: TOTP (RFC 6238; SHA-1, 6 digits, 30 seconds, as every authenticator app expects), with one step of
clock drift allowed either way, and a code that was used once can't be used again.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import struct
import time
import urllib.parse

from cryptography.exceptions import InvalidKey
from cryptography.hazmat.primitives.kdf.argon2 import Argon2id

MEMORY_KIB = 64 * 1024
ITERATIONS = 3
LANES = 4
SALT_SIZE = 16
HASH_SIZE = 32
MIN_LENGTH = 10
MAX_LENGTH = 1024  # a longer "password" only makes the server hash megabytes

_PREFIX = "$argon2id$v=19$"


class PasswordError(ValueError):
    """A password that can't be used; the message says why, in English (the caller translates)."""


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii").rstrip("=")


def _unb64(text: str) -> bytes:
    return base64.b64decode(text + "=" * (-len(text) % 4), validate=True)


def check_new(password: str, *, user: str = "") -> None:
    """Raise PasswordError if password is too weak to accept for a new account or a change."""
    if not isinstance(password, str):
        raise PasswordError("not a password")
    if len(password) < MIN_LENGTH:
        raise PasswordError(f"use at least {MIN_LENGTH} characters")
    if len(password) > MAX_LENGTH:
        raise PasswordError(f"use at most {MAX_LENGTH} characters")
    if len(set(password)) < 4:
        raise PasswordError("use more different characters")
    if user and user.lower() in password.lower():
        raise PasswordError("don't put the account name in the password")


def _derive(password: str, salt: bytes, *, memory: int, iterations: int, lanes: int, pepper: bytes | None) -> bytes:
    return Argon2id(salt=salt, length=HASH_SIZE, iterations=iterations, lanes=lanes, memory_cost=memory,
                    secret=pepper or None).derive(password.encode("utf-8"))


def hash_password(password: str, pepper: bytes | None = None) -> str:
    """The PHC string to store for password."""
    if not isinstance(password, str) or not password or len(password) > MAX_LENGTH:
        raise PasswordError("not a password")
    salt = secrets.token_bytes(SALT_SIZE)
    digest = _derive(password, salt, memory=MEMORY_KIB, iterations=ITERATIONS, lanes=LANES, pepper=pepper)
    return f"{_PREFIX}m={MEMORY_KIB},t={ITERATIONS},p={LANES}${_b64(salt)}${_b64(digest)}"


def _parse(stored: str) -> tuple[int, int, int, bytes, bytes]:
    if not isinstance(stored, str) or not stored.startswith(_PREFIX):
        raise ValueError("not an argon2id hash")
    params, salt, digest = stored[len(_PREFIX):].split("$")
    values = dict(p.split("=", 1) for p in params.split(","))
    m, t, p = int(values["m"]), int(values["t"]), int(values["p"])
    if not (8 * p <= m <= 4 * 1024 * 1024 and 1 <= t <= 20 and 1 <= p <= 64):
        raise ValueError("argon2id parameters out of range")
    return m, t, p, _unb64(salt), _unb64(digest)


def _dummy() -> str:
    """A hash with today's settings that no password matches, to spend the same time when there is no account."""
    return f"{_PREFIX}m={MEMORY_KIB},t={ITERATIONS},p={LANES}${_b64(bytes(SALT_SIZE))}${_b64(bytes(HASH_SIZE))}"


def verify_password(password: str, stored: str | None, pepper: bytes | None = None) -> bool:
    """True when password matches stored. stored=None (no such account) still spends the same time and is False."""
    if not isinstance(password, str) or not password or len(password) > MAX_LENGTH:
        password = "\x00"
    try:
        m, t, p, salt, digest = _parse(stored or _dummy())
    except (ValueError, KeyError):
        m, t, p, salt, digest = _parse(_dummy())
        stored = None
    try:
        Argon2id(salt=salt, length=len(digest), iterations=t, lanes=p, memory_cost=m,
                 secret=pepper or None).verify(password.encode("utf-8"), digest)
    except InvalidKey:
        return False
    return bool(stored)


def needs_rehash(stored: str) -> bool:
    """True when stored was made with weaker settings than today's; rehash it at the next good sign-in."""
    try:
        m, t, p, _salt, digest = _parse(stored)
    except (ValueError, KeyError):
        return True
    return m < MEMORY_KIB or t < ITERATIONS or len(digest) < HASH_SIZE


# ------------------------------------------------------------------------------------------------------------ TOTP
TOTP_STEP = 30
TOTP_DIGITS = 6
TOTP_SECRET_SIZE = 20  # 160 bits, as RFC 4226 recommends


def new_totp_secret() -> bytes:
    return secrets.token_bytes(TOTP_SECRET_SIZE)


def totp_secret_text(secret: bytes) -> str:
    """The secret as authenticator apps take it when typed by hand (base32, no padding)."""
    return base64.b32encode(secret).decode("ascii").rstrip("=")


def totp_uri(secret: bytes, account: str, issuer: str = "ALICE") -> str:
    """otpauth:// link for the QR code an authenticator app scans."""
    label = urllib.parse.quote(f"{issuer}:{account}")
    query = urllib.parse.urlencode({"secret": totp_secret_text(secret), "issuer": issuer, "algorithm": "SHA1",
                                    "digits": TOTP_DIGITS, "period": TOTP_STEP})
    return f"otpauth://totp/{label}?{query}"


def totp_at(secret: bytes, step: int) -> str:
    mac = hmac.new(secret, struct.pack(">Q", step), hashlib.sha1).digest()
    offset = mac[-1] & 0x0F
    code = (struct.unpack(">I", mac[offset:offset + 4])[0] & 0x7FFFFFFF) % 10 ** TOTP_DIGITS
    return str(code).zfill(TOTP_DIGITS)


def check_totp(secret: bytes, code: str, last_step: int = -1, now: float | None = None) -> int | None:
    """The time step code belongs to, if it is valid now (one step of drift either way) and newer than last_step,
    the step of the last code accepted for this account. Store the returned step as the new last_step; None means
    refuse."""
    code = "".join(str(code).split())
    if len(code) != TOTP_DIGITS or not code.isdigit():
        return None
    step = int((time.time() if now is None else now) // TOTP_STEP)
    found = None
    for s in (step - 1, step, step + 1):  # check all three, so the time taken doesn't say which one matched
        if hmac.compare_digest(totp_at(secret, s), code) and s > last_step and found is None:
            found = s
    return found
