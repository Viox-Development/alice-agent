"""`alice server api` (#1054): the server's secret and keys, and a sign-up that makes the account's folder."""

from __future__ import annotations

import json

import pytest

from alice import cloud, hosts
from alice.account import api as ap
from alice.account import crypto, device, serve
from alice.account import passwords as pw
from alice.config import alice_home


class MemoryStore:
    name = "memory"

    def __init__(self):
        self.data: dict[str, bytes] = {}

    def save(self, device_id: str, secret: bytes) -> None:
        self.data[device_id] = secret

    def load(self, device_id: str) -> bytes:
        try:
            return self.data[device_id]
        except KeyError:
            raise device.DeviceKeyError("missing") from None

    def delete(self, device_id: str) -> None:
        self.data.pop(device_id, None)


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(pw, "MEMORY_KIB", 64)
    monkeypatch.setattr(pw, "ITERATIONS", 1)
    monkeypatch.setattr(pw, "LANES", 1)
    device.forget_cache()
    yield
    device.forget_cache()


def test_the_secret_is_made_once_and_kept_out_of_the_data_folder():
    keys = MemoryStore()
    first = serve.server_secret(keys)
    again = serve.server_secret(keys)
    assert len(first) == 32 and again == first
    folder = alice_home()
    assert all(first not in p.read_bytes() for p in folder.rglob("*") if p.is_file())


def test_a_lost_secret_is_an_error_not_a_new_secret():
    keys = MemoryStore()
    serve.server_secret(keys)
    keys.data.clear()
    with pytest.raises(device.DeviceKeyError):
        serve.server_secret(keys)


def test_a_sign_up_makes_the_account_folder_for_the_server(tmp_path):
    root = alice_home()
    account_api = serve.build(root, MemoryStore())
    phone = crypto.DeviceKeys.generate()
    secret = pw.new_totp_secret()
    now = account_api._clock()
    body = json.dumps({"name": "hayat", "password": "correct horse battery", "totp_secret": crypto.b64(secret),
                       "totp_code": pw.totp_at(secret, int(now // pw.TOTP_STEP)), "device": phone.public.to_dict(),
                       "invite": account_api.store.make_invite(),
                       "device_name": "Phone", "kind": "phone"}).encode()
    r = account_api.handle("POST", "/v1/signup", ap.sign_request(phone, "POST", "/v1/signup", body, now), body, "a")
    assert r.status == 200, r.body
    assert r.body["account"] in hosts.accounts(root)
    assert serve.database(root).exists()
    account_api.store.close()


def test_the_sync_starts_with_the_api_and_stops_before_the_store_closes(monkeypatch):
    import sys
    import types

    events = []

    class Syncer:
        def stop(self):
            events.append("stop")

    def start(account_api, root, keys):
        events.append(("start", root, keys))
        return Syncer()

    fake = types.ModuleType("alice.sync.server")
    fake.start = start
    package = types.ModuleType("alice.sync")
    package.server = fake
    monkeypatch.setitem(sys.modules, "alice.sync", package)
    monkeypatch.setitem(sys.modules, "alice.sync.server", fake)
    keys = MemoryStore()
    syncer = serve.start_sync(object(), alice_home(), keys)
    assert events == [("start", alice_home(), keys)]
    syncer.stop()
    assert events[-1] == "stop"


def test_a_build_without_the_sync_just_has_none(monkeypatch):
    import sys

    monkeypatch.setitem(sys.modules, "alice.sync.server", None)  # an import of it fails
    assert serve.start_sync(object(), alice_home(), MemoryStore()) is None


def test_the_command_checks_its_options(capsys):
    code = cloud.server_cmd(["api", "--port", "x"])
    assert code == 2
    code = cloud.server_cmd(["api", "--wat"])
    assert code == 2
    assert "usage: alice server api" in capsys.readouterr().err


def test_it_refuses_to_listen_beyond_this_machine_without_tls(monkeypatch, capsys):
    monkeypatch.setattr(device, "default_store", MemoryStore)
    code = cloud.server_cmd(["api", "--host", "0.0.0.0", "--port", "0"])
    assert code == 1
    assert "TLS" in capsys.readouterr().err


def test_the_vault_limits_come_from_the_server_config(tmp_path, monkeypatch, capsys):
    from alice.account import store as st

    monkeypatch.setenv("ALICE_SERVER_ROOT", str(tmp_path))
    assert serve.vault_limits(alice_home()) == st.VaultLimits()  # no config: the defaults
    (tmp_path / "config.toml").write_text("[server]\nvault_max_items = 7\nvault_writes_per_minute = -1\n",
                                          encoding="utf-8")
    account_api = serve.build(alice_home(), MemoryStore())
    assert account_api.store.limits == st.VaultLimits(vault_max_items=7)
    account_api.store.close()
    (tmp_path / "config.toml").write_text("[server\nvault_max_items = 7\n", encoding="utf-8")
    assert serve.vault_limits(alice_home()) == st.VaultLimits()  # a broken config never turns the limits off
    assert "defaults" in capsys.readouterr().err
