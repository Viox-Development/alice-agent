"""A device's side of the ALICE account (#1054): sign-up to shared secrets, approval, recovery and rotation."""

from __future__ import annotations

import json

import pytest

from alice.account import api as ap
from alice.account import client as cl
from alice.account import crypto
from alice.account import passwords as pw
from alice.account import store as st
from alice.account import vault as vt

SECRET = b"s" * 32
PASSWORD = "correct horse battery"
URL = "https://alice.example"


class Clock:
    now = 1_800_000_000.0

    def __call__(self):
        return self.now


@pytest.fixture(autouse=True)
def fast_argon(monkeypatch):
    monkeypatch.setattr(pw, "MEMORY_KIB", 64)
    monkeypatch.setattr(pw, "ITERATIONS", 1)
    monkeypatch.setattr(pw, "LANES", 1)


class Server:
    def __init__(self, tmp_path):
        self.clock = Clock()
        self.store = st.AccountStore(tmp_path / "accounts.sqlite3", SECRET, clock=self.clock)
        self.keys = crypto.DeviceKeys.generate()
        self.api = ap.AccountAPI(self.store, self.keys.public, clock=self.clock)
        self.seen: list[tuple[str, dict, bytes]] = []

    def transport(self, method, path, headers, body):
        self.seen.append((path, dict(headers), body))
        r = self.api.handle(method, path, headers, body, "1.2.3.4")
        return r.status, json.loads(json.dumps(r.body))

    def code(self, secret):
        self.clock.now += pw.TOTP_STEP
        return pw.totp_at(secret, int(self.clock.now // pw.TOTP_STEP))


@pytest.fixture
def server(tmp_path):
    s = Server(tmp_path)
    yield s
    s.store.close()


def device(server, tmp_path, name, kind="phone", keys=None):
    keys = keys or crypto.DeviceKeys.generate()
    return cl.AccountClient(URL, keys, kind, name, transport=server.transport, clock=server.clock,
                            path=tmp_path / name / "session.json")


def sign_up(server, tmp_path):
    phone = device(server, tmp_path, "phone")
    secret, text = phone.new_totp()
    assert text
    code = phone.sign_up("hayat", PASSWORD, secret, server.code(secret))
    return phone, secret, code


def add(server, tmp_path, approver, secret, name, kind="desktop"):
    new = device(server, tmp_path, name, kind)
    state = new.sign_in("hayat", PASSWORD, server.code(secret))
    assert state == "pending"
    shown, print_ = new.approval_code()
    approver.approve(new.keys.device_id, shown, print_)
    return new


def test_a_secret_put_on_the_phone_opens_on_the_laptop_and_the_server_never_sees_the_devices_vault(server, tmp_path):
    phone, secret, recovery = sign_up(server, tmp_path)
    key = crypto.parse_recovery_code(recovery)
    assert len(key) == crypto.KEY_SIZE
    phone.put("cloud", "openai", b"sk-1")
    phone.put("devices", "pc-only", b"local")
    laptop = add(server, tmp_path, phone, secret, "laptop")
    opened = laptop.items("cloud")
    assert opened == {"openai": b"sk-1"}
    got = laptop.get("devices", "pc-only")
    assert got == b"local"
    held = server.store.vault_keys(phone.account, st.SERVER)
    assert set(held) == {"cloud"}
    raw = b"".join(body for _, _, body in server.seen)
    assert b"sk-1" not in raw and b"local" not in raw and PASSWORD.encode() in raw  # only the password crosses


def test_the_session_survives_a_restart_sealed_to_the_device(server, tmp_path):
    phone, _, _ = sign_up(server, tmp_path)
    phone.put("cloud", "k", b"v")
    text = (tmp_path / "phone" / "session.json").read_text()
    assert phone._tokens["access"] not in text and phone._tokens["refresh"] not in text
    again = device(server, tmp_path, "phone", keys=phone.keys)
    got = again.get("cloud", "k")
    assert again.signed_in and got == b"v"
    stranger = device(server, tmp_path, "phone")  # same file, other keys: not trusted
    assert not stranger.signed_in


def test_a_sign_in_goes_along_when_the_server_gets_a_new_address(server, tmp_path, monkeypatch):
    def at(url, keys, name="phone"):
        return cl.AccountClient(url, keys, "phone", name, transport=server.transport, clock=server.clock,
                                path=tmp_path / name / "session.json")

    phone, _, _ = sign_up(server, tmp_path)
    phone.put("cloud", "k", b"v")
    monkeypatch.setattr(cl, "DEFAULT_SERVER", "https://new.example")
    assert not at("https://new.example", phone.keys).signed_in  # just another server: nothing is taken over
    monkeypatch.setattr(cl, "FORMER_SERVERS", (URL,))
    moved = at(URL, phone.keys)
    assert moved.url == "https://new.example" and moved.signed_in and moved.get("cloud", "k") == b"v"
    assert moved._server == phone._server and moved._pin == phone._pin and moved._vault_pins == phone._vault_pins
    saved = json.loads((tmp_path / "phone" / "session.json").read_text())
    assert saved["url"] == "https://new.example"
    again = at("https://new.example", phone.keys)
    assert again.signed_in and again.get("cloud", "k") == b"v"
    old_code = moved.invite()["text"].replace("new.example", "alice.example")  # shown by an ALICE from before the move
    joined = at("https://new.example", crypto.DeviceKeys.generate(), "tablet")
    assert joined.join(old_code) == "pending"


def test_an_expired_access_token_is_refreshed_once(server, tmp_path):
    phone, _, _ = sign_up(server, tmp_path)
    server.clock.now += st.ACCESS_TTL + 1
    listed = phone.devices()
    assert len(listed) == 1
    server.clock.now += st.REFRESH_TTL + 1
    with pytest.raises(cl.AccountClientError):
        phone.devices()
    assert not phone.signed_in


def test_approval_needs_the_fingerprint_from_the_new_device(server, tmp_path):
    phone, secret, _ = sign_up(server, tmp_path)
    laptop = device(server, tmp_path, "laptop", "desktop")
    laptop.sign_in("hayat", PASSWORD, server.code(secret))
    shown, _ = laptop.approval_code()
    other = cl.fingerprint(crypto.DeviceKeys.generate().public)
    with pytest.raises(cl.AccountClientError, match="fingerprint"):
        phone.approve(laptop.keys.device_id, shown, other)
    with pytest.raises(cl.AccountClientError):
        laptop.items("cloud")
    phone.approve(laptop.keys.device_id, shown, cl.fingerprint(laptop.keys.public).lower().replace("-", " "))
    opened = laptop.items("cloud")
    assert opened == {}


def test_the_recovery_code_lets_a_new_device_in_when_every_old_one_is_gone(server, tmp_path):
    phone, secret, recovery = sign_up(server, tmp_path)
    phone.put("devices", "k", b"v")
    fresh = device(server, tmp_path, "fresh", "phone")
    state = fresh.sign_in("hayat", PASSWORD, server.code(secret))
    assert state == "pending"
    with pytest.raises(cl.AccountClientError):
        fresh.recover("not a code")
    fresh.recover(recovery)
    got = fresh.get("devices", "k")
    assert got == b"v"


def test_removing_a_device_moves_the_vaults_to_new_keys(server, tmp_path):
    phone, secret, recovery = sign_up(server, tmp_path)
    laptop = add(server, tmp_path, phone, secret, "laptop")
    phone.put("cloud", "k", b"v1")
    old_key = laptop._vault_keys()["cloud"]
    new_code = phone.revoke(laptop.keys.device_id)
    assert new_code and new_code != recovery
    state = phone._request("GET", "/v1/vaults")["vaults"]
    assert state["cloud"]["generation"] == 2 and not state["cloud"]["rotate"]
    phone.put("cloud", "k", b"v2")
    stored = phone._request("POST", "/v1/vaults/items", {"vault": "cloud"})["items"]["k"]
    with pytest.raises(vt.VaultError):
        vt.open_item(old_key, phone.account, "k", crypto.unb64(stored))
    got = phone.get("cloud", "k")
    assert got == b"v2"
    # the old recovery code no longer works, the new one does
    fresh = device(server, tmp_path, "fresh")
    fresh.sign_in("hayat", PASSWORD, server.code(secret))
    with pytest.raises(cl.AccountClientError):
        fresh.recover(recovery)
    fresh.recover(new_code)
    got = fresh.get("cloud", "k")
    assert got == b"v2"


def test_revoking_with_the_recovery_code_keeps_it(server, tmp_path):
    phone, secret, recovery = sign_up(server, tmp_path)
    laptop = add(server, tmp_path, phone, secret, "laptop")
    new_code = phone.revoke(laptop.keys.device_id, recovery)
    assert new_code == ""
    fresh = device(server, tmp_path, "fresh")
    fresh.sign_in("hayat", PASSWORD, server.code(secret))
    fresh.recover(recovery)
    opened = fresh.items("devices")
    assert opened == {}


def test_a_server_with_new_keys_is_refused(server, tmp_path):
    phone, secret, _ = sign_up(server, tmp_path)
    server.api.server_keys = crypto.DeviceKeys.generate().public
    with pytest.raises(cl.AccountClientError, match="keys changed"):
        phone.sign_in("hayat", PASSWORD, server.code(secret))


def test_only_https_beyond_this_machine():
    url = cl.check_url("https://alice.example/")
    assert url == "https://alice.example"
    url = cl.check_url("http://127.0.0.1:8445")
    assert url == "http://127.0.0.1:8445"
    for bad in ("http://alice.example", "ftp://x", "https://user@alice.example", "https://alice.example/?t=1", ""):
        with pytest.raises(cl.AccountClientError):
            cl.check_url(bad)


def test_sign_out_forgets_the_tokens(server, tmp_path):
    phone, _, _ = sign_up(server, tmp_path)
    phone.sign_out()
    assert not phone.signed_in
    with pytest.raises(cl.AccountClientError, match="signed in"):
        phone.devices()


def test_a_rotation_that_fails_halfway_still_hands_over_the_new_recovery_code(server, tmp_path, monkeypatch):
    phone, secret, recovery = sign_up(server, tmp_path)
    laptop = add(server, tmp_path, phone, secret, "laptop")
    phone.put("devices", "k", b"v")
    real = server.store.rotate
    calls = []

    def flaky(account, by, name, *args, **more):
        calls.append(name)
        if len(calls) == 2:
            raise st.AccountError("The vault changed meanwhile; load it again.")
        return real(account, by, name, *args, **more)

    monkeypatch.setattr(server.store, "rotate", flaky)
    with pytest.raises(cl.AccountClientError) as failed:
        phone.revoke(laptop.keys.device_id)
    new_code = failed.value.recovery_code
    assert new_code and new_code != recovery
    monkeypatch.setattr(server.store, "rotate", real)
    again = phone.rotate(new_code)
    assert again == ""
    fresh = device(server, tmp_path, "fresh")
    fresh.sign_in("hayat", PASSWORD, server.code(secret))
    fresh.recover(new_code)
    got = fresh.get("devices", "k")
    assert got == b"v"


def test_a_new_recovery_code_replaces_the_old_one(server, tmp_path):
    phone, secret, recovery = sign_up(server, tmp_path)
    new_code = phone.new_recovery_code()
    fresh = device(server, tmp_path, "fresh")
    fresh.sign_in("hayat", PASSWORD, server.code(secret))
    with pytest.raises(cl.AccountClientError):
        fresh.recover(recovery)
    fresh.recover(new_code)
    opened = fresh.items("cloud")
    assert opened == {}
