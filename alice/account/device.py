"""This device's identity in the ALICE account (#1054): its key pairs, made on first use and kept protected here.

The public part is ALICE_HOME/device/device.json (id, public keys, how the private keys are kept). The private keys
never leave the machine and are never written in the clear:

* Windows: in ALICE_HOME/device/, encrypted with DPAPI, so only this Windows user can read them;
* macOS and Linux desktops: in the OS keyring (Keychain, Secret Service or KWallet);
* a server, or any machine without a keyring: in ALICE_HOME/device/, encrypted with the 32-byte key in the file that
  ALICE_KEY_FILE names. That file must be outside ALICE_HOME and readable only by its owner, so a copy of the data
  folder alone (a backup, a stolen disk image of it) doesn't give the keys away.

When none of these is available the device has no identity and says what to set up; it never falls back to keeping
the keys unprotected.
"""

from __future__ import annotations

import json
import os
import stat
import sys
import threading
import time
from pathlib import Path
from typing import Protocol

from alice.account import crypto
from alice.config import alice_home
from alice.keyfile import hide

KEYRING_SERVICE = "alice-device"
_lock = threading.Lock()
_cache: dict[str, crypto.DeviceKeys] = {}


class DeviceKeyError(RuntimeError):
    """This device's keys can't be made, kept or read; the message says what to do."""


def folder() -> Path:
    return alice_home() / "device"


def info_file() -> Path:
    return folder() / "device.json"


class Store(Protocol):
    name: str

    def save(self, device_id: str, secret: bytes) -> None: ...
    def load(self, device_id: str) -> bytes: ...
    def delete(self, device_id: str) -> None: ...


def _write_private(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        hide(tmp)
        f.write(data)
    os.replace(tmp, path)


def too_open(mode: int) -> bool:
    """True when a key file's mode lets anyone but its owner read or write it."""
    return bool(mode & (stat.S_IRWXG | stat.S_IRWXO))


class KeyFileStore:
    """Private keys in ALICE_HOME/device/, encrypted with a key kept in a separate file."""

    name = "key-file"

    def __init__(self, key_file: Path):
        self.key_file = key_file

    def _key(self) -> bytes:
        path = self.key_file
        try:
            home = alice_home().resolve()
            real = path.resolve()
        except OSError as e:
            raise DeviceKeyError(f"ALICE_KEY_FILE can't be read: {e}") from e
        if real == home or home in real.parents:
            raise DeviceKeyError("ALICE_KEY_FILE must be outside ALICE_HOME, so the data folder alone can't open the "
                                 "device keys")
        try:
            st = path.stat()
            data = path.read_bytes()
        except OSError as e:
            raise DeviceKeyError(f"ALICE_KEY_FILE can't be read: {e}") from e
        if sys.platform != "win32" and too_open(st.st_mode):
            raise DeviceKeyError("ALICE_KEY_FILE must be readable only by its owner (chmod 600)")
        if len(data) != crypto.KEY_SIZE:
            raise DeviceKeyError("ALICE_KEY_FILE must hold exactly 32 random bytes "
                                 "(make one with: head -c 32 /dev/urandom > FILE)")
        return data

    def _path(self, device_id: str) -> Path:
        return folder() / f"keys-{device_id}.bin"

    def save(self, device_id: str, secret: bytes) -> None:
        _write_private(self._path(device_id), crypto.encrypt(self._key(), secret, "device-keys", device_id.encode()))

    def load(self, device_id: str) -> bytes:
        try:
            data = self._path(device_id).read_bytes()
        except OSError as e:
            raise DeviceKeyError(f"this device's keys are missing: {e}") from e
        try:
            return crypto.decrypt(self._key(), data, "device-keys", device_id.encode())
        except crypto.CryptoError:
            raise DeviceKeyError("this device's keys can't be opened with ALICE_KEY_FILE (another key?)") from None

    def delete(self, device_id: str) -> None:
        self._path(device_id).unlink(missing_ok=True)


class DpapiStore:
    """Windows: private keys in ALICE_HOME/device/, encrypted for this Windows user with DPAPI."""

    name = "dpapi"

    def _path(self, device_id: str) -> Path:
        return folder() / f"keys-{device_id}.dpapi"

    def save(self, device_id: str, secret: bytes) -> None:
        from alice import timeline

        try:
            _write_private(self._path(device_id), timeline.protect(secret))
        except OSError as e:
            raise DeviceKeyError(f"Windows couldn't protect this device's keys: {e}") from e

    def load(self, device_id: str) -> bytes:
        from alice import timeline

        try:
            return timeline.unprotect(self._path(device_id).read_bytes())
        except OSError as e:
            raise DeviceKeyError(f"this device's keys can't be read: {e}") from e

    def delete(self, device_id: str) -> None:
        self._path(device_id).unlink(missing_ok=True)


class KeyringStore:
    """macOS and Linux desktops: private keys in the OS keyring, one entry per device id."""

    name = "keyring"

    def _keyring(self):
        try:
            import keyring
        except ImportError:
            raise DeviceKeyError("the keyring package is missing: pip install keyring") from None
        return keyring

    def save(self, device_id: str, secret: bytes) -> None:
        kr = self._keyring()
        try:
            kr.set_password(KEYRING_SERVICE, device_id, crypto.b64(secret))
            back = kr.get_password(KEYRING_SERVICE, device_id)  # read back: the backend really stored it
        except Exception as e:  # noqa: BLE001 - every keyring backend has its own errors
            raise DeviceKeyError(f"the OS keyring isn't available ({e}); on a server set ALICE_KEY_FILE") from e
        if back != crypto.b64(secret):
            raise DeviceKeyError("the OS keyring didn't keep this device's keys; on a server set ALICE_KEY_FILE")

    def load(self, device_id: str) -> bytes:
        kr = self._keyring()
        try:
            text = kr.get_password(KEYRING_SERVICE, device_id)
        except Exception as e:  # noqa: BLE001
            raise DeviceKeyError(f"the OS keyring isn't available: {e}") from e
        if not text:
            raise DeviceKeyError("this device's keys are missing from the OS keyring")
        return crypto.unb64(text)

    def delete(self, device_id: str) -> None:
        try:
            self._keyring().delete_password(KEYRING_SERVICE, device_id)
        except Exception:  # noqa: BLE001 - nothing to delete
            pass


def default_store() -> Store:
    key_file = os.environ.get("ALICE_KEY_FILE", "")
    if key_file:
        return KeyFileStore(Path(key_file).expanduser())
    if sys.platform == "win32":
        return DpapiStore()
    return KeyringStore()


def _read_info() -> dict | None:
    try:
        data = json.loads(info_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def public() -> crypto.PublicKeys | None:
    """This device's public keys, if it has an identity yet (never makes one)."""
    data = _read_info()
    try:
        return crypto.PublicKeys.from_dict(data["keys"]) if data else None
    except (KeyError, TypeError, ValueError):
        return None


def _load(data: dict, store: Store) -> crypto.DeviceKeys:
    try:
        pub = crypto.PublicKeys.from_dict(data["keys"])
        device_id = data["id"]
    except (KeyError, TypeError, ValueError):
        raise DeviceKeyError(f"{info_file()} is damaged") from None
    if device_id != pub.device_id:
        raise DeviceKeyError(f"{info_file()} doesn't match its keys")
    if data.get("store") != store.name:
        raise DeviceKeyError(f"this device's keys are kept in '{data.get('store')}', but this ALICE uses "
                             f"'{store.name}' (ALICE_KEY_FILE set or unset?)")
    try:
        keys = crypto.DeviceKeys.from_bytes(store.load(device_id))
    except ValueError:
        raise DeviceKeyError("this device's keys are damaged") from None
    if keys.public != pub:
        raise DeviceKeyError("this device's private keys don't match its public keys")
    return keys


def this_device(store: Store | None = None) -> crypto.DeviceKeys:
    """This device's keys, made and stored on first use. Two processes starting at once end up with the same keys:
    the public file is linked in place only if none is there yet, and the loser drops what it stored."""
    store = store or default_store()
    path = info_file()
    cache_key = f"{path}|{store.name}"
    with _lock:
        if cache_key in _cache:
            return _cache[cache_key]
        data = _read_info()
        if data is None:
            keys = crypto.DeviceKeys.generate()
            store.save(keys.device_id, keys.to_bytes())
            info = {"id": keys.device_id, "keys": keys.public.to_dict(), "store": store.name,
                    "created": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
            tmp.write_text(json.dumps(info, indent=1) + "\n", encoding="utf-8")
            try:
                os.link(tmp, path)
            except FileExistsError:
                store.delete(keys.device_id)
                data = _read_info()
                if data is None:
                    raise DeviceKeyError(f"{path} is damaged") from None
                keys = _load(data, store)
            finally:
                tmp.unlink(missing_ok=True)
        else:
            keys = _load(data, store)
        _cache[cache_key] = keys
        return keys


def forget_cache() -> None:
    with _lock:
        _cache.clear()
