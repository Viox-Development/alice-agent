"""The account server's HTTP API (#1054): signed requests, sign-up to vaults, and serving only behind TLS."""

from __future__ import annotations

import json
import threading
import urllib.request

import pytest

from alice.account import api as ap
from alice.account import crypto
from alice.account import devicelog as dl
from alice.account import passwords as pw
from alice.account import store as st
from alice.account import vault as vt

SECRET = b"s" * 32
PASSWORD = "correct horse battery"


class Clock:
    now = 1_800_000_000.0

    def __call__(self):
        return self.now


@pytest.fixture(autouse=True)
def fast_argon(monkeypatch):
    monkeypatch.setattr(pw, "MEMORY_KIB", 64)
    monkeypatch.setattr(pw, "ITERATIONS", 1)
    monkeypatch.setattr(pw, "LANES", 1)


class Client:
    def __init__(self, server, kind="phone", name="Phone"):
        self.server, self.keys, self.kind, self.name = server, crypto.DeviceKeys.generate(), kind, name
        self.tokens: dict = {}
        self.address = "1.2.3.4"

    def call(self, method, path, data=None, auth=True, sign=True, headers=None):
        body = b"" if data is None else json.dumps(data).encode()
        h = ap.sign_request(self.keys, method, path, body, now=self.server.clock.now) if sign else {}
        if auth and self.tokens:
            h["Authorization"] = "Bearer " + self.tokens["access"]
        h.update(headers or {})
        r = self.server.api.handle(method, path, h, body, self.address)
        return r.status, r.body

    def ok(self, method, path, data=None, **kw):
        status, body = self.call(method, path, data, **kw)
        assert status == 200, body
        return body

    def device_fields(self):
        return {"device": self.keys.public.to_dict(), "device_name": self.name, "kind": self.kind}

    def code(self, secret):
        self.server.clock.now += pw.TOTP_STEP
        return pw.totp_at(secret, int(self.server.clock.now // pw.TOTP_STEP))


class Server:
    def __init__(self, tmp_path):
        self.clock = Clock()
        self.store = st.AccountStore(tmp_path / "accounts.sqlite3", SECRET, clock=self.clock)
        self.keys = crypto.DeviceKeys.generate()
        self.api = ap.AccountAPI(self.store, self.keys.public, clock=self.clock)


@pytest.fixture
def server(tmp_path):
    s = Server(tmp_path)
    yield s
    s.store.close()


def signup(server, phone, name="hayat"):
    totp = phone.ok("POST", "/v1/totp", auth=False, sign=False)
    secret = crypto.unb64(totp["secret"])
    body = phone.ok("POST", "/v1/signup", {"name": name, "password": PASSWORD, "totp_secret": totp["secret"],
                                           "totp_code": phone.code(secret), **phone.device_fields()}, auth=False)
    phone.tokens = body["tokens"]
    return body["account"], secret


def test_the_whole_way_from_sign_up_to_a_shared_secret(server):
    phone = Client(server)
    account, secret = signup(server, phone)
    info = phone.ok("GET", "/v1/server", auth=False, sign=False)
    assert crypto.PublicKeys.from_dict(info["keys"]) == server.keys.public
    keys = {n: vt.new_key(n) for n in vt.VAULTS}
    recovery = crypto.new_key()
    phone.ok("POST", "/v1/log/start", {"record": dl.root(account, phone.keys, "phone")})
    state = dl.replay(account, phone.ok("GET", "/v1/log")["log"])
    rec = dl.make(state, phone.keys, phone.keys.device_id, "recovery", keys=crypto.recovery_signer(recovery).public)
    wrap = {"devices": {phone.keys.device_id: crypto.b64(vt.wrap_for(keys["devices"], account, phone.keys.public,
                                                                     "phone"))},
            "cloud": {phone.keys.device_id: crypto.b64(vt.wrap_for(keys["cloud"], account, phone.keys.public, "phone")),
                      st.SERVER: crypto.b64(vt.wrap_for(keys["cloud"], account, server.keys.public, "server"))}}
    phone.ok("POST", "/v1/vaults/create", {
        "keys": wrap, "recovery": {n: crypto.b64(vt.recovery_wrap(k, account, recovery)) for n, k in keys.items()},
        "verifier": crypto.b64(vt.recovery_verifier(recovery)), "record": rec})
    phone.ok("POST", "/v1/vaults/put", {"vault": "cloud", "name": "openai",
                                        "data": crypto.b64(vt.seal_item(keys["cloud"], account, "openai", b"sk-1"))})

    laptop = Client(server, kind="desktop", name="Laptop")
    body = laptop.ok("POST", "/v1/signin", {"name": "hayat", "password": PASSWORD, "totp_code": laptop.code(secret),
                                            **laptop.device_fields()}, auth=False)
    laptop.tokens = body["tokens"]
    assert body["device"]["state"] == "pending"
    vaults = laptop.ok("GET", "/v1/vaults")
    assert vaults["vaults"]["cloud"]["key"] is None
    status, _ = laptop.call("POST", "/v1/vaults/items", {"vault": "cloud"})
    assert status == 403
    code = laptop.ok("POST", "/v1/devices/code")["code"]
    state = dl.replay(account, laptop.ok("GET", "/v1/log")["log"])  # a pending device can read the log
    add = dl.make(state, phone.keys, phone.keys.device_id, "add", laptop.keys.device_id, laptop.keys.public, "desktop")
    phone.ok("POST", "/v1/devices/approve", {"device": laptop.keys.device_id, "code": code, "record": add})
    phone.ok("POST", "/v1/vaults/keys", {"device": laptop.keys.device_id, "keys": {
        n: crypto.b64(vt.wrap_for(k, account, laptop.keys.public, "desktop")) for n, k in keys.items()}})

    held = laptop.ok("GET", "/v1/vaults")["vaults"]["cloud"]
    key = vt.unwrap(laptop.keys, account, "cloud", held["generation"], crypto.unb64(held["key"]))
    items = laptop.ok("POST", "/v1/vaults/items", {"vault": "cloud"})["items"]
    opened = vt.open_item(key, account, "openai", crypto.unb64(items["openai"]))
    assert opened == b"sk-1"
    listed = phone.ok("GET", "/v1/devices")
    assert [d["state"] for d in listed["devices"]] == ["approved", "approved"]
    signins = phone.ok("GET", "/v1/signins")
    assert {s["method"] for s in signins["signins"]} >= {"sign-up", "password", "approved"}


def test_a_used_proof_stays_used_across_a_restart(server, tmp_path):
    """#1516: the used proofs were only in memory; a restart inside the minute forgot them."""
    phone = Client(server)
    signup(server, phone)
    headers = ap.sign_request(phone.keys, "GET", "/v1/devices", b"", now=server.clock.now)
    headers["Authorization"] = "Bearer " + phone.tokens["access"]
    assert server.api.handle("GET", "/v1/devices", headers, b"", "a").status == 200
    server.store.close()  # alice-api restarts
    server.store = st.AccountStore(tmp_path / "accounts.sqlite3", SECRET, clock=server.clock)
    server.api = ap.AccountAPI(server.store, server.keys.public, clock=server.clock)
    resp = server.api.handle("GET", "/v1/devices", headers, b"", "a")
    assert resp.status == 401 and "already used" in json.dumps(resp.body)
    # old proofs go once their time stamp is refused anyway
    server.clock.now += 3 * ap.CLOCK_SKEW
    fresh = ap.sign_request(phone.keys, "GET", "/v1/devices", b"", now=server.clock.now)
    fresh["Authorization"] = headers["Authorization"]
    server.api.handle("GET", "/v1/devices", fresh, b"", "a")
    assert server.store._row("SELECT count(*) FROM used_proofs")[0] == 1


def test_a_stolen_access_token_is_useless_without_the_device_key(server):
    phone = Client(server)
    signup(server, phone)
    thief = Client(server)
    thief.tokens = phone.tokens
    status, _ = thief.call("GET", "/v1/devices")
    assert status == 401
    status, _ = phone.call("GET", "/v1/devices", sign=False)
    assert status == 401


def test_a_signed_request_works_once_and_only_for_a_minute(server):
    phone = Client(server)
    signup(server, phone)
    headers = ap.sign_request(phone.keys, "GET", "/v1/devices", b"", now=server.clock.now)
    headers["Authorization"] = "Bearer " + phone.tokens["access"]
    resp = server.api.handle("GET", "/v1/devices", headers, b"", "a")
    assert resp.status == 200
    resp = server.api.handle("GET", "/v1/devices", headers, b"", "a")
    assert resp.status == 401  # replayed
    late = ap.sign_request(phone.keys, "GET", "/v1/devices", b"", now=server.clock.now - ap.CLOCK_SKEW - 5)
    late["Authorization"] = headers["Authorization"]
    resp = server.api.handle("GET", "/v1/devices", late, b"", "a")
    assert resp.status == 401


def test_the_signature_covers_the_path_and_body(server):
    phone = Client(server)
    account, _ = signup(server, phone)
    body = json.dumps({"device": "dev_x"}).encode()
    headers = ap.sign_request(phone.keys, "POST", "/v1/devices/code", body, now=server.clock.now)
    headers["Authorization"] = "Bearer " + phone.tokens["access"]
    resp = server.api.handle("POST", "/v1/devices/revoke", headers, body, "a")
    assert resp.status == 401
    resp = server.api.handle("POST", "/v1/devices/code", headers, body + b" ", "a")
    assert resp.status == 401


def test_sign_up_and_sign_in_must_be_signed_by_the_device_they_name(server):
    phone = Client(server)
    totp = phone.ok("POST", "/v1/totp", auth=False, sign=False)
    other = crypto.DeviceKeys.generate()
    status, body = phone.call("POST", "/v1/signup", {
        "name": "hayat", "password": PASSWORD, "totp_secret": totp["secret"],
        "totp_code": phone.code(crypto.unb64(totp["secret"])), "device": other.public.to_dict(),
        "device_name": "Phone", "kind": "phone"}, auth=False)
    assert status == 401 and server.store.account_id("hayat") is None


def test_sign_in_failures_are_401_with_one_message(server):
    phone = Client(server)
    _, secret = signup(server, phone)
    laptop = Client(server, kind="desktop")
    status, body = laptop.call("POST", "/v1/signin", {"name": "hayat", "password": "wrong password here",
                                                      "totp_code": laptop.code(secret), **laptop.device_fields()},
                               auth=False)
    assert status == 401 and "Sign-in failed" in body["error"]


def test_refresh_through_the_api(server):
    phone = Client(server)
    signup(server, phone)
    proof = phone.keys.sign("token-refresh", st.AccountStore.refresh_message(phone.tokens["refresh"]))
    body = phone.ok("POST", "/v1/refresh", {"refresh": phone.tokens["refresh"], "device": phone.keys.device_id,
                                            "proof": crypto.b64(proof)}, auth=False, sign=False)
    phone.tokens = body["tokens"]
    phone.ok("GET", "/v1/devices")


def test_sign_ups_from_one_address_are_limited(server):
    for i in range(ap.SIGNUPS_PER_HOUR):
        signup(server, Client(server), name=f"user{i}")
    extra = Client(server)
    totp = extra.ok("POST", "/v1/totp", auth=False, sign=False)
    status, _ = extra.call("POST", "/v1/signup", {
        "name": "late", "password": PASSWORD, "totp_secret": totp["secret"],
        "totp_code": extra.code(crypto.unb64(totp["secret"])), **extra.device_fields()}, auth=False)
    assert status == 429


def test_bad_requests_get_clean_errors(server):
    api = server.api
    resp = api.handle("GET", "/nope", {}, b"", "a")
    assert resp.status == 404
    resp = api.handle("POST", "/v1/signin", {}, b"not json", "a")
    assert resp.status == 400
    resp = api.handle("POST", "/v1/signin", {}, b"[]", "a")
    assert resp.status == 400
    resp = api.handle("POST", "/v1/signin", {}, b"{}", "a")
    assert resp.status == 400
    resp = api.handle("POST", "/v1/signin", {}, b"x" * (ap.MAX_BODY + 1), "a")
    assert resp.status == 413
    resp = api.handle("GET", "/v1/devices?token=x", {}, b"", "a")
    assert resp.status == 404  # no tokens in URLs


def test_the_server_listens_beyond_this_machine_only_with_tls(server):
    with pytest.raises(ValueError, match="TLS"):
        ap.make_server(server.api, host="0.0.0.0", port=0)


def test_it_serves_json_over_http_on_loopback(server):
    httpd = ap.make_server(server.api, port=0)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        port = httpd.server_address[1]
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/v1/server", timeout=5) as r:
            assert r.headers["Cache-Control"] == "no-store"
            assert json.loads(r.read())["keys"] == server.keys.public.to_dict()
    finally:
        httpd.shutdown()
        httpd.server_close()


def _vault_with_items(server, names):
    phone = Client(server)
    account, phone.totp = signup(server, phone)
    key = vt.new_key("cloud")
    wrap = {"devices": {phone.keys.device_id: crypto.b64(vt.wrap_for(vt.new_key("devices"), account, phone.keys.public,
                                                                     "phone"))},
            "cloud": {phone.keys.device_id: crypto.b64(vt.wrap_for(key, account, phone.keys.public, "phone")),
                      st.SERVER: crypto.b64(vt.wrap_for(key, account, server.keys.public, "server"))}}
    recovery = crypto.new_key()
    phone.ok("POST", "/v1/log/start", {"record": dl.root(account, phone.keys, "phone")})
    state = dl.replay(account, phone.ok("GET", "/v1/log")["log"])
    rec = dl.make(state, phone.keys, phone.keys.device_id, "recovery", keys=crypto.recovery_signer(recovery).public)
    phone.ok("POST", "/v1/vaults/create", {
        "keys": wrap, "recovery": {n: crypto.b64(vt.recovery_wrap(vt.new_key(n), account, recovery)) for n in vt.VAULTS},
        "verifier": crypto.b64(vt.recovery_verifier(recovery)), "record": rec})
    for n in names:
        phone.ok("POST", "/v1/vaults/put", {"vault": "cloud", "name": n,
                                            "data": crypto.b64(vt.seal_item(key, account, n, b"v-" + n.encode()))})
    return phone, account, key


def test_a_vault_is_listed_without_its_items_and_read_a_few_at_a_time(server):
    phone, account, key = _vault_with_items(server, ["a", "b", "c"])
    listed = phone.ok("POST", "/v1/vaults/list", {"vault": "cloud"})["items"]
    assert set(listed) == {"a", "b", "c"}
    assert all(set(v) == {"size", "updated", "by"} and v["size"] > 0 for v in listed.values())
    assert listed["a"]["by"] == phone.keys.device_id
    got = phone.ok("POST", "/v1/vaults/get", {"vault": "cloud", "names": ["a", "c", "missing"]})["items"]
    assert set(got) == {"a", "c"}  # a missing one is just absent
    assert vt.open_item(key, account, "c", crypto.unb64(got["c"])) == b"v-c"


def test_list_and_get_need_a_device_that_holds_the_vault(server):
    _vault_with_items(server, ["a"])
    stranger = Client(server)
    signup(server, stranger, name="other")
    for path, data in (("/v1/vaults/list", {"vault": "cloud"}), ("/v1/vaults/get", {"vault": "cloud", "names": ["a"]})):
        status, _ = stranger.call("POST", path, data)
        assert status == 403  # never another account's vault
        status, _ = Client(server).call("POST", path, data)
        assert status == 401


def test_get_checks_what_it_is_asked_for(server):
    phone, *_ = _vault_with_items(server, ["a"])
    for names in (None, [], "a", [1], ["x" * 201], [f"n{i}" for i in range(ap.MAX_GET_ITEMS + 1)]):
        status, _ = phone.call("POST", "/v1/vaults/get", {"vault": "cloud", "names": names})
        assert status == 400, names


def test_get_refuses_more_than_the_byte_limit(server, monkeypatch):
    phone, *_ = _vault_with_items(server, ["a", "b"])
    monkeypatch.setattr(ap, "MAX_GET_BYTES", 10)
    status, body = phone.call("POST", "/v1/vaults/get", {"vault": "cloud", "names": ["a", "b"]})
    assert status == 413, body


def _put(phone, account, key, name, value=b"v"):
    return phone.call("POST", "/v1/vaults/put", {"vault": "cloud", "name": name,
                                                  "data": crypto.b64(vt.seal_item(key, account, name, value))})


def test_a_full_account_gets_507_and_keeps_what_it_had(server):
    phone, account, key = _vault_with_items(server, ["a"])
    server.store.limits = st.VaultLimits(vault_max_items=1)
    status, body = _put(phone, account, key, "b")
    assert status == 507 and "full" in body["error"]
    assert set(phone.ok("POST", "/v1/vaults/list", {"vault": "cloud"})["items"]) == {"a"}
    phone.ok("POST", "/v1/vaults/delete", {"vault": "cloud", "name": "a"})
    assert _put(phone, account, key, "b")[0] == 200


def test_vault_writes_are_limited_per_account_and_the_budget_fills_up_again(server):
    phone, account, key = _vault_with_items(server, [])
    other = Client(server)
    signup(server, other, name="other")
    server.store.limits = st.VaultLimits(vault_writes_per_minute=2)
    assert _put(phone, account, key, "a")[0] == 200
    assert phone.ok("POST", "/v1/vaults/delete", {"vault": "cloud", "name": "a"}) == {}  # a delete counts too
    status, body = _put(phone, account, key, "b")
    assert status == 429, body
    assert "b" not in phone.ok("POST", "/v1/vaults/list", {"vault": "cloud"})["items"]
    assert other.call("POST", "/v1/vaults/delete", {"vault": "cloud", "name": "x"})[0] != 429  # its own budget
    server.clock.now += 30  # half a minute brings back one write
    assert _put(phone, account, key, "b")[0] == 200
    assert _put(phone, account, key, "c")[0] == 429


def test_vault_write_bytes_are_limited_per_hour(server):
    phone, account, key = _vault_with_items(server, [])
    size = len(vt.seal_item(key, account, "a", b"x" * 1000))
    server.store.limits = st.VaultLimits(vault_write_bytes_per_hour=size * 2)
    assert _put(phone, account, key, "a", b"x" * 1000)[0] == 200
    assert _put(phone, account, key, "b", b"x" * 1000)[0] == 200
    assert _put(phone, account, key, "c", b"x")[0] == 429
    server.clock.now += 600  # ten minutes bring back a sixth of the bytes: a small item, not a large one
    assert _put(phone, account, key, "c", b"x" * 1000)[0] == 429
    assert _put(phone, account, key, "c", b"x")[0] == 200


def test_a_pending_device_cant_spend_the_accounts_write_budget(server):
    phone, account, key = _vault_with_items(server, [])
    server.store.limits = st.VaultLimits(vault_writes_per_minute=1)
    laptop = Client(server, kind="desktop", name="Laptop")
    body = laptop.ok("POST", "/v1/signin", {"name": "hayat", "password": PASSWORD,
                                            "totp_code": laptop.code(phone.totp),
                                            **laptop.device_fields()}, auth=False)
    laptop.tokens = body["tokens"]
    for _ in range(3):
        assert _put(laptop, account, key, "x")[0] == 403
        assert laptop.call("POST", "/v1/vaults/delete", {"vault": "cloud", "name": "x"})[0] == 403
    assert _put(phone, account, key, "a")[0] == 200
