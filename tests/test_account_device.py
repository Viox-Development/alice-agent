"""This device's identity (#1054): made once, kept protected, never written in the clear."""

from __future__ import annotations

import json
import os
import sys
import threading

import pytest

from alice.account import crypto, device
from alice.account.device import DeviceKeyError, KeyFileStore


@pytest.fixture(autouse=True)
def fresh_cache():
    device.forget_cache()
    yield
    device.forget_cache()


@pytest.fixture
def key_file(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("ALICE_HOME", str(home))
    path = tmp_path / "secrets" / "alice.key"
    path.parent.mkdir()
    path.write_bytes(os.urandom(32))
    os.chmod(path, 0o600)
    return path


class MemoryStore:
    name = "memory"

    def __init__(self):
        self.items = {}

    def save(self, device_id, secret):
        self.items[device_id] = secret

    def load(self, device_id):
        if device_id not in self.items:
            raise DeviceKeyError("missing")
        return self.items[device_id]

    def delete(self, device_id):
        self.items.pop(device_id, None)


def test_the_identity_is_made_once_and_kept(key_file):
    store = KeyFileStore(key_file)
    keys = device.this_device(store)
    device.forget_cache()
    again = device.this_device(store)
    assert again.public == keys.public
    info = json.loads(device.info_file().read_text())
    assert info["id"] == keys.device_id and info["store"] == "key-file"
    assert device.public() == keys.public


def test_private_keys_are_never_on_disk_in_the_clear(key_file):
    keys = device.this_device(KeyFileStore(key_file))
    raw = keys.to_bytes()
    for p in device.folder().iterdir():
        data = p.read_bytes()
        assert raw[1:33] not in data and raw[33:] not in data, p
    secret = device.folder() / f"keys-{keys.device_id}.bin"
    if sys.platform != "win32":
        assert secret.stat().st_mode & 0o077 == 0


def test_the_wrong_key_file_cannot_open_the_keys(key_file, tmp_path):
    device.this_device(KeyFileStore(key_file))
    device.forget_cache()
    other = tmp_path / "secrets" / "other.key"
    other.write_bytes(os.urandom(32))
    os.chmod(other, 0o600)
    with pytest.raises(DeviceKeyError):
        device.this_device(KeyFileStore(other))


def test_a_key_file_inside_the_data_folder_is_refused(key_file):
    inside = device.folder().parent / "alice.key"
    inside.write_bytes(os.urandom(32))
    os.chmod(inside, 0o600)
    with pytest.raises(DeviceKeyError, match="outside"):
        device.this_device(KeyFileStore(inside))
    assert not device.info_file().exists()


@pytest.mark.parametrize("mode,bad", [(0o100600, False), (0o100400, False), (0o100640, True), (0o100604, True),
                                      (0o100660, True), (0o100700, False), (0o100610, True)])
def test_only_owner_only_modes_pass(mode, bad):
    assert device.too_open(mode) is bad


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permissions")
def test_an_open_key_file_is_refused(key_file, monkeypatch):
    monkeypatch.setattr(device, "too_open", lambda mode: True)  # instead of really loosening the file
    with pytest.raises(DeviceKeyError, match="600"):
        device.this_device(KeyFileStore(key_file))


@pytest.mark.parametrize("size", [0, 16, 64])
def test_a_key_file_of_the_wrong_size_is_refused(key_file, size):
    key_file.write_bytes(os.urandom(size))
    with pytest.raises(DeviceKeyError, match="32"):
        device.this_device(KeyFileStore(key_file))


def test_a_store_that_fails_leaves_no_identity_behind(key_file):
    class Broken(MemoryStore):
        def save(self, device_id, secret):
            raise DeviceKeyError("no keyring")

    with pytest.raises(DeviceKeyError):
        device.this_device(Broken())
    assert not device.info_file().exists()


def test_tampered_public_file_is_refused(key_file):
    store = MemoryStore()
    keys = device.this_device(store)
    device.forget_cache()
    info = json.loads(device.info_file().read_text())
    info["keys"]["box"] = crypto.DeviceKeys.generate().public.to_dict()["box"]
    device.info_file().write_text(json.dumps(info))
    with pytest.raises(DeviceKeyError):
        device.this_device(store)
    assert keys.device_id in store.items


def test_switching_stores_is_reported_not_silently_remade(key_file):
    device.this_device(MemoryStore())
    device.forget_cache()
    with pytest.raises(DeviceKeyError, match="memory"):
        device.this_device(KeyFileStore(key_file))


def test_two_threads_starting_at_once_get_the_same_identity(key_file, monkeypatch):
    store = MemoryStore()
    results = []
    gate = threading.Barrier(4)

    def start():
        gate.wait()
        results.append(device.this_device(store).device_id)

    threads = [threading.Thread(target=start) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(set(results)) == 1
    assert list(store.items) == results[:1]


def test_a_second_process_that_lost_the_race_drops_its_keys(key_file, monkeypatch):
    store = MemoryStore()
    first = device.this_device(store)
    device.forget_cache()
    real_read = device._read_info
    calls = []

    def read_once_missing():  # this process looked before the other one wrote device.json
        calls.append(1)
        return None if len(calls) == 1 else real_read()

    monkeypatch.setattr(device, "_read_info", read_once_missing)
    again = device.this_device(store)
    assert again.public == first.public
    assert list(store.items) == [first.device_id]  # the loser's keys were deleted


def test_the_default_store_follows_the_platform(monkeypatch, tmp_path):
    monkeypatch.setenv("ALICE_KEY_FILE", str(tmp_path / "k"))
    assert device.default_store().name == "key-file"
    monkeypatch.delenv("ALICE_KEY_FILE")
    assert device.default_store().name == ("dpapi" if sys.platform == "win32" else "keyring")


def test_the_keyring_store_names_each_device_and_reads_back(monkeypatch):
    saved = {}

    class FakeKeyring:
        @staticmethod
        def set_password(service, user, value):
            saved[(service, user)] = value

        @staticmethod
        def get_password(service, user):
            return saved.get((service, user))

        @staticmethod
        def delete_password(service, user):
            saved.pop((service, user))

    monkeypatch.setitem(sys.modules, "keyring", FakeKeyring)
    store = device.KeyringStore()
    store.save("dev_a", b"secret")
    assert saved == {("alice-device", "dev_a"): crypto.b64(b"secret")}
    assert store.load("dev_a") == b"secret"
    store.delete("dev_a")
    with pytest.raises(DeviceKeyError):
        store.load("dev_a")


def test_a_keyring_that_drops_writes_is_refused(monkeypatch):
    class Forgetful:
        @staticmethod
        def set_password(service, user, value):
            pass

        @staticmethod
        def get_password(service, user):
            return None

    monkeypatch.setitem(sys.modules, "keyring", Forgetful)
    with pytest.raises(DeviceKeyError, match="ALICE_KEY_FILE"):
        device.KeyringStore().save("dev_a", b"secret")
