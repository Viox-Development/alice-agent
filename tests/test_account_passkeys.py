"""Passkey sign-in (#1054) against the account API, offline: a software authenticator (EC P-256, attestation "none")
makes real registrations and assertions, py_webauthn verifies them, and the account store is a real SQLite file."""

from __future__ import annotations

import hashlib
import json
import secrets
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from http.client import HTTPConnection
from threading import Thread

import cbor2
import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec

from alice.account import api, client, crypto, devicelog, passkeys, passwords, store
from alice.app import account_panel

HOST = "login.example.test"
ORIGIN = "https://" + HOST
BASE = "/v1/passkeys"
PASSWORD = "synthetic test password only"
CERT = bytes(range(32))
APP_ORIGIN = "android:apk-key-hash:" + crypto.b64(CERT)
UP, UV, BE, BS, AT = 1, 4, 8, 16, 64


class Clock:
    now = 1_800_000_000

    def __call__(self):
        return self.now


class Client:
    """A device: its own keys, signed requests, and the tokens it holds."""

    def __init__(self, server):
        self.server = server
        self.keys = crypto.DeviceKeys.generate()
        self.access = ""

    def call(self, path, data=None, status=200, *, sign=True, headers=None, address="192.0.2.1"):
        method = "GET" if data is None else "POST"
        body = json.dumps(data).encode() if data is not None else b""
        h = api.sign_request(self.keys, method, path, body, self.server._clock()) if sign else {}
        if self.access:
            h["Authorization"] = "Bearer " + self.access
        h.update({"Host": HOST, "Origin": ORIGIN, **(headers or {})})
        r = self.server.handle(method, path, h, body, address)
        if status is None:
            return r.status
        assert r.status == status, r.body
        return r.body

    def device(self):
        return {"device": self.keys.public.to_dict(), "device_name": "Browser", "kind": "desktop"}

    def begin(self, register=False):
        path = "/register/begin" if register else "/login/begin"
        return self.call(BASE + path, {} if register else self.device())["publicKey"]

    def finish(self, reply, status=200, **kwargs):
        return self.call(BASE + "/login/finish", {**self.device(), **reply}, status, **kwargs)

    def signup(self, name):
        self.totp = passwords.new_totp_secret()
        now = self.server._clock()
        self.account, self.tokens = self.server.store.create_account(
            name, PASSWORD, self.totp, passwords.totp_at(self.totp, int(now // passwords.TOTP_STEP)),
            self.keys.public, "Owner", "desktop", "192.0.2.1",
        )
        self.access = self.tokens.access
        self.server.store.start_log(self.account, self.keys.device_id, devicelog.root(self.account, self.keys, "desktop"))


class Authenticator:
    """What a phone's or a laptop's platform authenticator does, minus the hardware."""

    def __init__(self):
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.id = secrets.token_bytes(32)

    def cose(self):
        n = self.key.public_key().public_numbers()
        return cbor2.dumps({1: 2, 3: -7, -1: 1, -2: n.x.to_bytes(32, "big"), -3: n.y.to_bytes(32, "big")})

    def reply(self, options, *, origin=ORIGIN, rp=HOST, flags=UP | UV, count=0, cross=False, challenge=None, swap=False):
        create = "user" in options
        client = json.dumps({"type": "webauthn." + ("get" if create == swap else "create"), "crossOrigin": cross,
                             "origin": origin, "challenge": challenge or options["challenge"]}).encode()
        auth = hashlib.sha256(rp.encode()).digest() + bytes([flags | (AT if create else 0)]) + count.to_bytes(4, "big")
        response = {"clientDataJSON": crypto.b64(client)}
        if create:
            self.handle = options["user"]["id"]
            auth += bytes(16) + len(self.id).to_bytes(2, "big") + self.id + self.cose()
            response["attestationObject"] = crypto.b64(cbor2.dumps({"fmt": "none", "authData": auth, "attStmt": {}}))
            response["transports"] = ["internal", "hybrid", "nonsense"]
        else:
            sig = self.key.sign(auth + hashlib.sha256(client).digest(), ec.ECDSA(hashes.SHA256()))
            response.update(authenticatorData=crypto.b64(auth), signature=crypto.b64(sig), userHandle=self.handle)
        return {"challenge": options["challenge"], "credential": {"type": "public-key", "id": crypto.b64(self.id),
                "rawId": crypto.b64(self.id), "response": response, "clientExtensionResults": {}}}

    def enroll(self, client, **kw):
        return client.call(BASE + "/register/finish", self.reply(client.begin(True), **kw))["id"]


@pytest.fixture
def owner(tmp_path, monkeypatch):
    monkeypatch.setattr(passwords, "MEMORY_KIB", 64)
    monkeypatch.setattr(passwords, "ITERATIONS", 1)
    monkeypatch.setattr(passwords, "LANES", 1)
    clock = Clock()
    accounts = store.AccountStore(tmp_path / "test.db", secrets.token_bytes(32), clock)
    try:
        server = api.AccountAPI(accounts, crypto.DeviceKeys.generate().public, clock)
        server.passkeys = passkeys.Passkeys(server, HOST, CERT)
        client = Client(server)
        client.signup("sample")
        yield client
    finally:
        accounts.close()


def test_register_then_sign_in_with_a_discoverable_passkey(owner):
    auth = Authenticator()
    opts = owner.begin(True)
    assert opts["rp"]["id"] == HOST and opts["authenticatorSelection"]["residentKey"] == "required"
    assert opts["authenticatorSelection"]["userVerification"] == "required"
    key = owner.call(BASE + "/register/finish", auth.reply(opts))["id"]
    assert owner.call(BASE) == {"rp_id": HOST, "passkeys": [
        {"id": key, "created": owner.server._clock(), "last_used": None, "transports": ["hybrid", "internal"],
         "synced": False}]}
    assert owner.begin(True)["excludeCredentials"][0]["id"] == key
    owner.call("/v1/signout", {})
    owner.access = ""
    opts = owner.begin()
    assert opts["rpId"] == HOST and opts["userVerification"] == "required" and not opts["allowCredentials"]
    assert owner.account not in json.dumps(opts)  # nobody is named before the passkey answers
    result = owner.finish(auth.reply(opts))
    assert result["account"] == owner.account and result["device"]["state"] == "approved"
    owner.access = result["tokens"]["access"]
    assert owner.call(BASE)["passkeys"][0]["last_used"] == owner.server._clock()
    assert owner.call("/v1/devices")["devices"]  # the tokens work like a password sign-in's
    log = {e["method"]: e["ok"] for e in owner.call("/v1/signins")["signins"]}
    assert log["passkey"] and log["passkey-register"]


def test_android_app_origin_is_accepted_and_assetlinks_are_published(owner):
    auth = Authenticator()
    auth.enroll(owner, origin=APP_ORIGIN)
    owner.finish(auth.reply(owner.begin(), origin=APP_ORIGIN))
    assert owner.server.passkeys.assetlinks() == [{
        "relation": ["delegate_permission/common.get_login_creds"],
        "target": {"namespace": "android_app", "package_name": "com.hayatexe.alice",
                   "sha256_cert_fingerprints": [":".join(f"{b:02X}" for b in CERT)]}}]
    no_app = passkeys.Passkeys(owner.server, HOST)
    assert no_app.assetlinks() is None and no_app.origins == [ORIGIN]


def test_the_android_app_adds_one_after_proving_it_with_another(owner):
    """AccountActivity.passkeyAdd: the server asks who holds the phone, a passkey answers that, and the new one is added."""
    first = Authenticator()
    first.enroll(owner, origin=APP_ORIGIN)
    owner.server._clock.now += 601
    assert owner.call(BASE + "/register/begin", {}, 403)["code"] == "confirm"
    owner.access = owner.finish(first.reply(owner.begin(), origin=APP_ORIGIN))["tokens"]["access"]
    second = Authenticator()
    second.enroll(owner, origin=APP_ORIGIN)
    assert len(owner.call(BASE)["passkeys"]) == 2
    other = Client(owner.server)  # somebody else's passkey proves nothing on this phone
    other.signup("other")
    foreign = Authenticator()
    foreign.enroll(other, origin=APP_ORIGIN)
    owner.server._clock.now += 601
    owner.finish(foreign.reply(owner.begin(), origin=APP_ORIGIN), 401)
    assert owner.call(BASE + "/register/begin", {}, 403)["code"] == "confirm"


def test_a_new_device_stays_pending_until_an_approved_one_approves_it(owner):
    auth = Authenticator()
    key = auth.enroll(owner)
    new = Client(owner.server)
    got = new.finish(auth.reply(new.begin()))
    assert got["device"]["state"] == "pending"
    new.access = got["tokens"]["access"]
    for path, data in ((BASE, None), (BASE + "/register/begin", {}), (BASE + "/remove", {"id": key}),
                       ("/v1/vaults/items", {"vault": "devices"}), ("/v1/gateway/online", None)):
        new.call(path, data, 403)
    code = new.call("/v1/devices/code", {})["code"]
    state = devicelog.replay(owner.account, owner.call("/v1/log")["log"])
    add = devicelog.make(state, owner.keys, owner.keys.device_id, "add", new.keys.device_id, new.keys.public, "desktop")
    owner.call("/v1/devices/approve", {"device": new.keys.device_id, "code": code, "record": add})
    assert new.finish(auth.reply(new.begin()))["device"]["state"] == "approved"
    revoke = devicelog.make(devicelog.check(state, add), owner.keys, owner.keys.device_id, "revoke", new.keys.device_id)
    owner.call("/v1/devices/revoke", {"device": new.keys.device_id, "record": revoke})
    new.call(BASE, status=401)
    new.finish(auth.reply(new.begin()), 401)  # a revoked device's keys stay refused


def test_registration_needs_a_signed_in_approved_device(owner):
    other = Client(owner.server)
    other.signup("other")
    stranger = Client(owner.server)
    stranger.access = owner.access  # someone else's token with their own keys
    stranger.call(BASE + "/register/begin", {}, 401)
    owner.call(BASE + "/register/begin", {}, 401, sign=False)  # an unsigned request
    owner.call(BASE + "/register/begin", {}, 401, headers={"Authorization": "Bearer alice_at_nothing"})
    opts = owner.begin(True)
    reply = Authenticator().reply(opts)
    other.call(BASE + "/register/finish", reply, 400)  # another account's device can't use this challenge (and burns it)
    owner.call(BASE + "/register/finish", reply, 400)
    assert owner.call(BASE + "/register/finish", Authenticator().reply(owner.begin(True)))["id"]


def test_replayed_challenge_and_replayed_assertion(owner):
    auth = Authenticator()
    key = auth.enroll(owner)
    opts = owner.begin()
    reply = auth.reply(opts)
    owner.finish(reply)
    owner.finish(reply, 401)  # the challenge was spent
    owner.finish(auth.reply(opts), 401)
    # a challenge made for one device can't be used by another device holding the same passkey
    thief = Client(owner.server)
    thief.finish(auth.reply(owner.begin()), 401)
    mine = owner.begin()
    thief.finish(auth.reply(mine), 401)
    owner.finish(auth.reply(mine), 401)  # ... and the failed try spent it
    owner.server._clock.now += passkeys.TTL
    expired = owner.begin()
    owner.server._clock.now += passkeys.TTL
    owner.finish(auth.reply(expired), 401)
    assert owner.call(BASE)["passkeys"][0]["id"] == key


@pytest.mark.parametrize("bad", [
    {"origin": "http://" + HOST}, {"origin": "https://sub." + HOST}, {"origin": "https://evil.test"},
    {"origin": "android:apk-key-hash:" + crypto.b64(bytes(32))},  # another app's signature
    {"rp": "example.test"}, {"rp": "sub." + HOST}, {"flags": UP}, {"flags": UV}, {"flags": UP | UV | BS},
    {"cross": True}, {"challenge": crypto.b64(bytes(32))}, {"swap": True},
])
def test_wrong_origin_rp_flags_or_challenge_fails_at_both_steps(owner, bad):
    auth = Authenticator()
    opts = owner.begin(True)
    spent = "challenge" not in bad  # a made-up challenge isn't ours to spend
    owner.call(BASE + "/register/finish", auth.reply(opts, **bad), 400)
    owner.call(BASE + "/register/finish", auth.reply(opts), 400 if spent else 200)  # a failed try spends the challenge
    if not spent:
        owner.call(BASE + "/remove", {"id": owner.call(BASE)["passkeys"][0]["id"]})
        auth = Authenticator()
    auth.enroll(owner)
    opts = owner.begin()
    owner.finish(auth.reply(opts, **bad), 401)
    assert any(not e.ok and e.method == "passkey" for e in owner.server.store.sign_ins(owner.account))
    if spent:
        owner.finish(auth.reply(opts), 401)
    assert owner.finish(auth.reply(owner.begin()))["account"] == owner.account  # the good passkey still works


def test_sign_count_must_go_up_and_a_bad_signature_is_refused(owner):
    auth = Authenticator()
    auth.enroll(owner, count=5)
    owner.finish(auth.reply(owner.begin(), count=6))
    for count in (0, 5, 6):
        owner.finish(auth.reply(owner.begin(), count=count), 401)  # a cloned authenticator shows as a regression
    owner.finish(auth.reply(owner.begin(), count=7))
    reply = auth.reply(owner.begin(), count=8)
    reply["credential"]["response"]["signature"] = crypto.b64(Authenticator().key.sign(b"x", ec.ECDSA(hashes.SHA256())))
    owner.finish(reply, 401)
    owner.finish(auth.reply(owner.begin(), count=8))


def test_counters_that_stay_zero_are_allowed_and_concurrent_finishes_cannot_both_win(owner):
    auth = Authenticator()
    auth.enroll(owner)  # synced passkeys report 0 forever
    owner.finish(auth.reply(owner.begin()))
    owner.finish(auth.reply(owner.begin()))
    owner.finish(auth.reply(owner.begin(), count=3))
    owner.finish(auth.reply(owner.begin()), 401)
    replies = [auth.reply(owner.begin(), count=4) for _ in range(2)]
    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(lambda reply: owner.finish(reply, None), replies)) == [200, 401]


def test_removed_passkey_unknown_passkey_and_unknown_account(owner):
    auth = Authenticator()
    key = auth.enroll(owner)
    pending = auth.reply(owner.begin())
    other = Client(owner.server)
    other.signup("other")
    other.call(BASE + "/remove", {"id": key}, 400)  # not theirs to remove
    assert owner.call(BASE + "/remove", {"id": key}) == {}
    owner.call(BASE + "/remove", {"id": key}, 400)
    assert owner.call(BASE)["passkeys"] == []
    owner.finish(pending, 401)
    owner.finish(auth.reply(owner.begin()), 401)
    ghost = Authenticator()  # a passkey no account knows (the account never existed, or was never registered)
    ghost.handle = crypto.b64(b"acc_000000000000000000000000")
    owner.finish(ghost.reply(owner.begin()), 401)
    methods = {e["method"] for e in owner.call("/v1/signins")["signins"]}
    assert {"passkey-register", "passkey-remove"} <= methods


def test_the_user_handle_must_name_the_passkeys_account(owner):
    auth = Authenticator()
    auth.enroll(owner)
    reply = auth.reply(owner.begin())
    reply["credential"]["response"]["userHandle"] = crypto.b64(b"acc_someone_else")
    owner.finish(reply, 401)


def test_failures_never_lock_the_owner_out_and_addresses_are_limited(owner):
    auth = Authenticator()
    auth.enroll(owner)
    for i in range(10):
        reply = auth.reply(owner.begin())
        response = reply["credential"]["response"]
        response["signature" if i % 2 else "userHandle"] = crypto.b64(b"incorrect")
        assert owner.finish(reply, 401) == {"error": passkeys.FAILED}
    owner.finish(auth.reply(owner.begin()))
    owner.server._clock.now += store.ADDRESS_WINDOW + 1
    for _ in range(store.ADDRESS_LIMIT):
        owner.finish({}, 401)  # failures from one address, someone else's behind the same router ...
    owner.call(BASE + "/login/begin", owner.device())  # ... don't keep the others there from their passkeys
    for _ in range(passkeys.REQUESTS_PER_MINUTE):
        owner.call(BASE + "/login/begin", owner.device(), address="192.0.2.2")
    owner.call(BASE + "/login/begin", owner.device(), 429, address="192.0.2.2")  # and a flood from another is cut
    owner.server._clock.now += 61
    owner.call(BASE + "/login/begin", owner.device(), address="192.0.2.2")


def test_sign_in_needs_the_devices_own_signature(owner):
    auth = Authenticator()
    auth.enroll(owner)
    new = Client(owner.server)
    new.call(BASE + "/login/begin", new.device(), 401, sign=False)
    new.finish(auth.reply(new.begin()), 401, sign=False)
    new.call(BASE + "/login/begin", {"device": owner.keys.public.to_dict()}, 401)  # someone else's keys, our signature


def test_passkeys_are_off_without_a_public_host(owner, tmp_path, monkeypatch):
    plain = Client(api.AccountAPI(owner.server.store, owner.keys.public, owner.server._clock))
    reply = plain.call(BASE + "/login/begin", {}, 404)
    assert "public_host" in reply["error"]
    for action in passkeys.ACTIONS:
        plain.call(BASE + "/" + action, {}, 404)
    plain.call(BASE, status=404)
    monkeypatch.delenv("ALICE_PUBLIC_HOST", raising=False)
    monkeypatch.delenv("ALICE_SERVER_ROOT", raising=False)
    assert passkeys.enable(plain.server, tmp_path) is None and plain.server.passkeys is None


def test_settings_come_from_config_first_then_the_environment(tmp_path, monkeypatch):
    monkeypatch.delenv("ALICE_PUBLIC_HOST", raising=False)
    monkeypatch.delenv("ALICE_SERVER_ROOT", raising=False)
    assert passkeys.server_settings(tmp_path) == ("", b"")
    monkeypatch.setenv("ALICE_PUBLIC_HOST", "Env.Example.Test")
    assert passkeys.server_settings(tmp_path) == ("env.example.test", b"")
    digest = ":".join(f"{b:02X}" for b in CERT)
    (tmp_path / "config.toml").write_text(f'[server]\npublic_host = "{HOST}"\nandroid_cert_sha256 = "{digest}"\n',
                                          encoding="utf-8")
    assert passkeys.server_settings(tmp_path) == (HOST, CERT)
    elsewhere = tmp_path / "root"
    elsewhere.mkdir()
    (elsewhere / "config.toml").write_text('[server]\npublic_host = "root.example.test"', encoding="utf-8")
    monkeypatch.setenv("ALICE_SERVER_ROOT", str(elsewhere))
    assert passkeys.server_settings(tmp_path) == ("root.example.test", b"")
    for bad in ("co", "127.0.0.1", "localhost", "bad.", ORIGIN, HOST + ":443", "*.test", "host.test/a", "a@b.co", 5):
        with pytest.raises(ValueError):
            passkeys.rp_id(bad)
    for bad in ("abc", "zz" * 32, "aa" * 31):
        with pytest.raises(ValueError):
            passkeys.cert_digest(bad)


def test_a_bad_setting_turns_passkeys_off_without_stopping_the_server(owner, tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("ALICE_SERVER_ROOT", raising=False)
    (tmp_path / "config.toml").write_text('[server]\npublic_host = "https://nope"', encoding="utf-8")
    assert passkeys.enable(owner.server, tmp_path) is None and owner.server.passkeys is None
    assert "Passkeys are off" in capsys.readouterr().err


def test_oversized_passkey_requests_are_refused(owner):
    owner.call(BASE + "/login/begin", {**owner.device(), "pad": "x" * passkeys.MAX_BODY}, 413)


def test_wrong_host_or_origin_header_is_refused(owner):
    for headers in ({"Origin": "null"}, {"Origin": "https://evil.test"}, {"Host": "other.example.test"}):
        owner.call(BASE, status=403, headers=headers)


def test_page_and_assetlinks_over_http(owner):
    httpd = api.make_server(owner.server, "127.0.0.1", 0)
    Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        def get(path, host=HOST, lang=""):
            conn = HTTPConnection("127.0.0.1", httpd.server_address[1], timeout=10)
            conn.request("GET", path, headers={"Host": host, "Accept-Language": lang})
            r = conn.getresponse()
            return r.status, dict(r.getheaders()), r.read()

        status, head, body = get("/.well-known/assetlinks.json")
        assert status == 200 and head["Content-Type"] == "application/json"
        assert json.loads(body)[0]["target"]["package_name"] == "com.hayatexe.alice"
        status, head, body = get("/passkeys")
        csp = head["Content-Security-Policy"]
        assert status == 200 and "default-src 'none'" in csp and "script-src 'self'" in csp
        assert "unsafe" not in csp and b"<script>" not in body and b" onclick" not in body
        for script in (b"/passkeys/account.js", b"/passkeys/passkeys.js", b"/passkeys/passkey-page.js"):
            assert script in body
            assert get(script.decode())[0] == 200
        assert "Geçiş anahtar".encode() in get("/passkeys", lang="tr")[2]
        assert get("/passkeys", host="other.example.test")[0] == 404
        owner.server.settings = replace(owner.server.settings, former_hosts=("old.example.test",))
        now = {"/account": "/account/signin", "/privacy": "/account/privacy"}
        for path in ("/", "/account", "/account/signin", "/passkeys", "/privacy", "/lumiere/scenes"):  # a former name of the server sends people on
            status, head, _ = get(path + "?a=//evil.example", host="old.example.test:443")
            assert status == 302 and head["Location"] == f"https://{HOST}{now.get(path, path)}"
        assert get("/account/nothing", host="old.example.test")[0] == 404
        conn = HTTPConnection("127.0.0.1", httpd.server_address[1], timeout=10)
        conn.request("GET", "/v1/server", headers={"Host": "old.example.test"})  # and goes on answering the apps
        assert conn.getresponse().status == 200
        assert get("/passkeys/../config.toml")[0] == 404
        assert get("/passkeys/nothing.js")[0] == 404
        owner.server.passkeys.android_cert = b""
        assert get("/.well-known/assetlinks.json")[0] == 404
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_desktop_settings_list_and_remove_passkeys(owner):
    """Settings → Account: the PC's client lists the passkeys and removes one; with passkeys off the section hides."""
    auth = Authenticator()
    key = auth.enroll(owner)
    pc = client.AccountClient("https://" + HOST, owner.keys, "desktop", "Owner", clock=owner.server._clock,
                              transport=lambda method, path, headers, body: _wire(owner, method, path, headers, body))
    pc._tokens = {"access": owner.access, "refresh": "x"}
    pc.state = "approved"
    assert [k["id"] for k in pc.passkeys()] == [key]
    pc.remove_passkey(key)
    assert pc.passkeys() == []
    off = client.AccountClient("https://" + HOST, owner.keys, "desktop", "Owner", clock=owner.server._clock,
                               transport=lambda method, path, headers, body: _wire(owner, method, path, headers, body, off=True))
    off._tokens = {"access": owner.access, "refresh": "x"}
    off.state = "approved"
    assert off.passkeys() is None
    panel = account_panel.AccountPanel()
    panel._client = pc
    assert panel.action("passkeys", {}) == {"ok": True, "available": True, "passkeys": []}
    panel._client = off
    assert panel.action("passkeys", {})["available"] is False


def _wire(owner, method, path, headers, body, off=False):
    server = api.AccountAPI(owner.server.store, owner.keys.public, owner.server._clock) if off else owner.server
    r = server.handle(method, path, {**headers, "Host": HOST}, body, "192.0.2.9")
    return r.status, json.loads(json.dumps(r.body))
