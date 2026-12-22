"""The account's two encrypted vaults (#1054 step 3), the part every device runs.

Each vault has its own symmetric key. A device holds that key wrapped with its own public key, so the server stores
only wrapped keys and ciphertext:

* the **devices vault** is wrapped only for the user's phones, desktops and PCs: the server can't read it;
* the **cloud vault** is wrapped for those devices and for the server, which is enrolled as a device of the account,
  because cloud chats need what is in it with every PC off.

Every key has a generation. Removing a device makes a new generation of each vault key it held, and the items are
encrypted again under it, so the removed device can't read anything written after that. The recovery key wraps each
vault key too, so losing every device doesn't lose the vaults.

Everything is bound to its account, vault, generation and (for an item) its name: a wrapped key or an item can't be
moved to another account, vault, generation or item without failing to open."""

from __future__ import annotations

import struct
from dataclasses import dataclass

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from alice.account import crypto

VAULTS = ("devices", "cloud")
SERVER_KIND = "server"
MAX_ITEM = 1024 * 1024  # a vault holds logins and keys, not files


class VaultError(Exception):
    pass


@dataclass(frozen=True)
class VaultKey:
    vault: str
    generation: int
    key: bytes

    def __post_init__(self) -> None:
        if self.vault not in VAULTS:
            raise VaultError(f"unknown vault {self.vault!r}")
        if not 1 <= self.generation < 2**31:
            raise VaultError("bad generation")

    def __repr__(self) -> str:  # never print the key
        return f"VaultKey({self.vault!r}, {self.generation})"


def may_hold(vault: str, kind: str) -> bool:
    """Whether a device of this kind may be given this vault's key: the server never gets the devices vault."""
    if vault not in VAULTS:
        raise VaultError(f"unknown vault {vault!r}")
    return vault == "cloud" or kind != SERVER_KIND


def new_key(vault: str) -> VaultKey:
    return VaultKey(vault, 1, crypto.new_key())


def next_key(current: VaultKey) -> VaultKey:
    """The next generation, after a device is removed."""
    return VaultKey(current.vault, current.generation + 1, crypto.new_key())


def _label(account: str, vault: str, generation: int) -> str:
    return f"vault {vault} generation {generation} of {account}"


def wrap_for(key: VaultKey, account: str, device: crypto.PublicKeys, kind: str) -> bytes:
    """key wrapped for one device of the account."""
    if not may_hold(key.vault, kind):
        raise VaultError("the server never gets the devices vault")
    return crypto.wrap_key(device, key.key, _label(account, key.vault, key.generation))


def unwrap(keys: crypto.DeviceKeys, account: str, vault: str, generation: int, wrapped: bytes) -> VaultKey:
    try:
        return VaultKey(vault, generation, crypto.unwrap_key(keys, wrapped, _label(account, vault, generation)))
    except crypto.CryptoError:
        raise VaultError("this device can't open that key") from None


def wrap_message(account: str, vault: str, generation: int, holder: str, wrapped: bytes) -> bytes:
    """What the device that wrapped a vault key signs ("vault-wrap"). A sealed box says nothing about who made it, so
    without this the server could hand a device a key of its own choosing and read what the device then encrypts.
    holder: the device the key is wrapped for ("server" for the server)."""
    parts = [account.encode(), vault.encode(), struct.pack(">I", generation), holder.encode(), wrapped]
    return b"".join(struct.pack(">I", len(p)) + p for p in parts)


def _item_aad(account: str, vault: str, generation: int, name: str) -> bytes:
    parts = [account.encode(), vault.encode(), struct.pack(">I", generation), name.encode()]
    return b"".join(struct.pack(">I", len(p)) + p for p in parts)


def check_name(name: str) -> str:
    if not isinstance(name, str) or not 1 <= len(name) <= 200 or any(c < " " for c in name):
        raise VaultError("bad item name")
    return name


def seal_item(key: VaultKey, account: str, name: str, value: bytes) -> bytes:
    """An item's value, encrypted under the vault key and bound to its name. The generation comes first, so a reader
    knows which key opens it."""
    check_name(name)
    if len(value) > MAX_ITEM:
        raise VaultError("item too large")
    aad = _item_aad(account, key.vault, key.generation, name)
    return struct.pack(">I", key.generation) + crypto.encrypt(key.key, value, "vault-item", aad=aad)


def item_generation(data: bytes) -> int:
    if len(data) < 4:
        raise VaultError("not a vault item")
    return struct.unpack(">I", data[:4])[0]


def open_item(key: VaultKey, account: str, name: str, data: bytes) -> bytes:
    if item_generation(data) != key.generation:
        raise VaultError("the item is under another generation of the key")
    try:
        return crypto.decrypt(key.key, data[4:], "vault-item", aad=_item_aad(account, key.vault, key.generation, name))
    except crypto.CryptoError:
        raise VaultError("the item doesn't open; it was changed or moved") from None


def reseal(old: VaultKey, new: VaultKey, account: str, items: dict[str, bytes]) -> dict[str, bytes]:
    """Every item opened with old and sealed again with new, for a rotation."""
    if old.vault != new.vault or new.generation != old.generation + 1:
        raise VaultError("a rotation goes to the next generation of the same vault")
    return {name: seal_item(new, account, name, open_item(old, account, name, data)) for name, data in items.items()}


def recovery_wrap(key: VaultKey, account: str, recovery: bytes) -> bytes:
    """key wrapped with the recovery key (the 32 bytes behind the recovery code)."""
    return crypto.encrypt(crypto.recovery_wrap_key(recovery), key.key, "vault-recovery",
                          aad=_label(account, key.vault, key.generation).encode())


def recovery_unwrap(recovery: bytes, account: str, vault: str, generation: int, wrapped: bytes) -> VaultKey:
    try:
        key = crypto.decrypt(crypto.recovery_wrap_key(recovery), wrapped, "vault-recovery",
                             aad=_label(account, vault, generation).encode())
    except crypto.CryptoError:
        raise VaultError("the recovery key doesn't open this vault") from None
    return VaultKey(vault, generation, key)


def recovery_verifier(recovery: bytes) -> bytes:
    """What a device sends the server to prove it has the recovery key. It is derived apart from the wrapping key, so
    the server, which keeps only its hash, learns nothing that opens a vault."""
    if len(recovery) != crypto.KEY_SIZE:
        raise VaultError("bad recovery key")
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=b"ALICE-account-v1 recovery-verifier").derive(
        recovery)
