"""The cryptography of the ALICE account (#1054): device keys, signatures, sealed boxes and key wrapping.

Only standard primitives, so the phone (Java, Android Keystore) and a browser (WebCrypto) can do exactly the same:

* signing: Ed25519
* encryption to a device: X25519 with a fresh key per message, HKDF-SHA256, AES-256-GCM ("sealed box")
* secret data under a symmetric key (vault items): AES-256-GCM with a random 96-bit nonce

Every signature and every ciphertext is bound to a context (what it is for) and the format version, so a value made
for one purpose can never be accepted for another (a signed device approval can't pass as a signed chat message, a
wrapped account key can't be opened as a vault item). Any failure to verify or decrypt raises CryptoError and never
says which part was wrong.
"""

from __future__ import annotations

import base64
import hashlib
import os
import secrets
from dataclasses import dataclass

from cryptography.exceptions import InvalidSignature, InvalidTag
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

VERSION = 1
KEY_SIZE = 32
NONCE_SIZE = 12
_PREFIX = b"ALICE-account-v1"
_RAW = serialization.Encoding.Raw


class CryptoError(Exception):
    """A signature didn't verify, or a ciphertext couldn't be opened (wrong key, wrong context, or changed)."""


def _context(context: str) -> bytes:
    if not context or not context.isascii() or "\x00" in context or len(context) > 64:
        raise ValueError(f"invalid context: {context!r}")
    return context.encode("ascii")


def _framed(*parts: bytes) -> bytes:
    """Length-prefixed concatenation: no two different part lists give the same bytes."""
    return b"".join(len(p).to_bytes(4, "big") + p for p in parts)


def new_key() -> bytes:
    """A fresh random 256-bit symmetric key (an account key, a vault key)."""
    return secrets.token_bytes(KEY_SIZE)


def _check_key(key: bytes) -> bytes:
    if not isinstance(key, (bytes, bytearray)) or len(key) != KEY_SIZE:
        raise ValueError("a key is 32 bytes")
    return bytes(key)


# ----------------------------------------------------------------------------------------------------- device keys
@dataclass(frozen=True)
class PublicKeys:
    """A device's public keys: sign (Ed25519) and box (X25519), 32 raw bytes each."""

    sign: bytes
    box: bytes

    def __post_init__(self) -> None:
        if len(self.sign) != 32 or len(self.box) != 32:
            raise ValueError("public keys are 32 bytes")

    @property
    def device_id(self) -> str:
        """Stable id of the device: derived from its signing key, so it can't be claimed by another key."""
        return "dev_" + hashlib.sha256(_PREFIX + b"device-id" + self.sign).hexdigest()[:32]

    def to_dict(self) -> dict[str, str]:
        return {"sign": b64(self.sign), "box": b64(self.box)}

    @classmethod
    def from_dict(cls, d: dict[str, str]) -> PublicKeys:
        return cls(unb64(d["sign"]), unb64(d["box"]))


class DeviceKeys:
    """A device's private keys. Keep them on the device; to_bytes() is only for its protected storage."""

    def __init__(self, sign: Ed25519PrivateKey, box: X25519PrivateKey):
        self._sign = sign
        self._box = box
        self.public = PublicKeys(sign.public_key().public_bytes(_RAW, serialization.PublicFormat.Raw),
                                 box.public_key().public_bytes(_RAW, serialization.PublicFormat.Raw))

    @classmethod
    def generate(cls) -> DeviceKeys:
        return cls(Ed25519PrivateKey.generate(), X25519PrivateKey.generate())

    def to_bytes(self) -> bytes:
        priv = serialization.PrivateFormat.Raw
        none = serialization.NoEncryption()
        return (bytes([VERSION]) + self._sign.private_bytes(_RAW, priv, none)
                + self._box.private_bytes(_RAW, priv, none))

    @classmethod
    def from_bytes(cls, data: bytes) -> DeviceKeys:
        if len(data) != 65 or data[0] != VERSION:
            raise ValueError("not device keys of this version")
        return cls(Ed25519PrivateKey.from_private_bytes(data[1:33]), X25519PrivateKey.from_private_bytes(data[33:]))

    @property
    def device_id(self) -> str:
        return self.public.device_id

    def sign(self, context: str, message: bytes) -> bytes:
        return self._sign.sign(_framed(_PREFIX, b"sign", _context(context), message))

    def open(self, sealed: bytes, context: str, aad: bytes = b"") -> bytes:
        """Open a box sealed to this device's public key (see seal())."""
        if len(sealed) < 1 + 32 + NONCE_SIZE + 16 or sealed[0] != VERSION:
            raise CryptoError("can't open")
        eph = sealed[1:33]
        try:
            shared = self._box.exchange(X25519PublicKey.from_public_bytes(eph))
        except ValueError:
            raise CryptoError("can't open") from None
        key = _seal_key(shared, eph, self.public.box, context)
        nonce = sealed[33:33 + NONCE_SIZE]
        try:
            return AESGCM(key).decrypt(nonce, sealed[33 + NONCE_SIZE:], _framed(sealed[:33], _context(context), aad))
        except InvalidTag:
            raise CryptoError("can't open") from None


def verify(public: PublicKeys, context: str, message: bytes, signature: bytes) -> None:
    """Raises CryptoError unless signature is the device's signature of message for this context."""
    try:
        Ed25519PublicKey.from_public_bytes(public.sign).verify(signature, _framed(_PREFIX, b"sign", _context(context),
                                                                                    message))
    except (InvalidSignature, ValueError):
        raise CryptoError("bad signature") from None


def _seal_key(shared: bytes, eph: bytes, recipient: bytes, context: str) -> bytes:
    if shared == bytes(32):  # a low-order public key: refuse instead of using an all-zero secret
        raise CryptoError("can't open")
    return HKDF(algorithm=hashes.SHA256(), length=KEY_SIZE, salt=eph + recipient,
                info=_framed(_PREFIX, b"seal", _context(context))).derive(shared)


def seal(recipient: PublicKeys, plaintext: bytes, context: str, aad: bytes = b"") -> bytes:
    """Encrypt to a device: only the holder of recipient's private box key can open it, and only for this context.
    Anyone can seal, so a sealed box says nothing about who sent it; sign it too when that matters."""
    eph = X25519PrivateKey.generate()
    eph_pub = eph.public_key().public_bytes(_RAW, serialization.PublicFormat.Raw)
    try:
        shared = eph.exchange(X25519PublicKey.from_public_bytes(recipient.box))
    except ValueError:
        raise CryptoError("bad recipient key") from None
    key = _seal_key(shared, eph_pub, recipient.box, context)
    head = bytes([VERSION]) + eph_pub
    nonce = os.urandom(NONCE_SIZE)
    return head + nonce + AESGCM(key).encrypt(nonce, plaintext, _framed(head, _context(context), aad))


# ------------------------------------------------------------------------------------------------ symmetric data
def encrypt(key: bytes, plaintext: bytes, context: str, aad: bytes = b"") -> bytes:
    """Encrypt with a symmetric key (AES-256-GCM, random nonce). aad: data the ciphertext is bound to, such as the
    item's name, so a ciphertext can't be moved to another item."""
    nonce = os.urandom(NONCE_SIZE)
    head = bytes([VERSION])
    return head + nonce + AESGCM(_check_key(key)).encrypt(nonce, plaintext, _framed(head, _context(context), aad))


def decrypt(key: bytes, data: bytes, context: str, aad: bytes = b"") -> bytes:
    if len(data) < 1 + NONCE_SIZE + 16 or data[0] != VERSION:
        raise CryptoError("can't decrypt")
    try:
        return AESGCM(_check_key(key)).decrypt(data[1:1 + NONCE_SIZE], data[1 + NONCE_SIZE:],
                                               _framed(data[:1], _context(context), aad))
    except InvalidTag:
        raise CryptoError("can't decrypt") from None


def wrap_key(recipient: PublicKeys, key: bytes, label: str) -> bytes:
    """Wrap a symmetric key (for example the account key) for one device. label names the key, so a wrapped key
    can't be passed off as another."""
    return seal(recipient, _check_key(key), "key-wrap", aad=label.encode("utf-8"))


def unwrap_key(keys: DeviceKeys, wrapped: bytes, label: str) -> bytes:
    key = keys.open(wrapped, "key-wrap", aad=label.encode("utf-8"))
    if len(key) != KEY_SIZE:
        raise CryptoError("can't open")
    return key


# ---------------------------------------------------------------------------------------------------- recovery key
_B32 = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"


def _recovery_check(key: bytes) -> bytes:
    return hashlib.sha256(_PREFIX + b"recovery" + key).digest()[:2]


def recovery_code(key: bytes) -> str:
    """The recovery key as the user writes it down: 55 base32 letters in groups of four, with a 16-bit checksum, so a
    mistyped letter is caught before it's used."""
    body = _check_key(key) + _recovery_check(key)
    text = base64.b32encode(body).decode("ascii").rstrip("=")
    return "-".join(text[i:i + 4] for i in range(0, len(text), 4))


def parse_recovery_code(code: str) -> bytes:
    """The key from a recovery code; spaces, dashes and case don't matter, 0/1/8 are read as O/I/B. ValueError when
    it isn't a valid code."""
    text = "".join(c for c in code.upper() if c not in " -\t\n").translate(str.maketrans("018", "OIB"))
    if len(text) != 55 or any(c not in _B32 for c in text):
        raise ValueError("not a recovery code")
    raw = base64.b32decode(text + "=" * (-len(text) % 8))
    key, check = raw[:KEY_SIZE], raw[KEY_SIZE:]
    if not secrets.compare_digest(check, _recovery_check(key)):
        raise ValueError("not a recovery code")
    return key


def recovery_wrap_key(code_key: bytes) -> bytes:
    """The key that wraps the account key for recovery, derived from the recovery key (already 256 random bits, so
    no slow hash is needed)."""
    return HKDF(algorithm=hashes.SHA256(), length=KEY_SIZE, salt=None,
                info=_framed(_PREFIX, b"recovery-wrap")).derive(_check_key(code_key))


def recovery_signer(code_key: bytes) -> DeviceKeys:
    """Keys derived from the recovery key. They only sign the device log entry that adds a device recovered with the
    code (devicelog.py), so a recovered device is vouched for by the code itself and not by the server's word."""
    seed = HKDF(algorithm=hashes.SHA256(), length=2 * KEY_SIZE, salt=None,
                info=_framed(_PREFIX, b"recovery-sign")).derive(_check_key(code_key))
    return DeviceKeys(Ed25519PrivateKey.from_private_bytes(seed[:KEY_SIZE]),
                      X25519PrivateKey.from_private_bytes(seed[KEY_SIZE:]))


# --------------------------------------------------------------------------------------------------------- base64
MAX_B64 = 1_500_000  # a sealed vault item of vault.MAX_ITEM (1 MiB), as text


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def unb64(text: str) -> bytes:
    if not isinstance(text, str) or len(text) > MAX_B64:
        raise ValueError("not base64")
    try:
        return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    except (ValueError, TypeError):
        raise ValueError("not base64") from None
