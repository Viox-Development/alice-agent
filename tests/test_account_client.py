"""A device's side of the ALICE account (#1054): sign-up to shared secrets, approval, recovery and rotation."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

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


class Under:
    """The account server as a real one answers: over HTTP, under a path of its name ("http://127.0.0.1:port/account"), with
    a site beside it that answers everything else with a page. A call it gets is checked without that path."""

    def __init__(self, handle, base="/account"):
        self.paths: list[str] = []
        seen = self.paths

        class Handler(BaseHTTPRequestHandler):
            def answer(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                seen.append(self.path)
                if self.path.startswith(base + "/v1/"):
                    r = handle(self.command, self.path.removeprefix(base), dict(self.headers), body, "1.2.3.4")
                    status, kind, out = r.status, "application/json", json.dumps(r.body).encode()
                else:
                    status, kind, out = 404, "text/html; charset=utf-8", b"<!doctype html><title>Not here</title>"
                self.send_response(status)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)

            do_GET = do_POST = answer

            def log_message(self, *args):
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.origin = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        self.url = self.origin + base
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


def test_every_former_address_moves_to_the_server_under_the_site(server, tmp_path):
    assert cl.DEFAULT_SERVER == "https://alicelabs.app/account" and len(cl.FORMER_SERVERS) == 2
    for n, was in enumerate(cl.FORMER_SERVERS):
        def at(url, keys, path=tmp_path / f"{n}.json"):
            return cl.AccountClient(url, keys, "phone", "phone", transport=server.transport, clock=server.clock, path=path)

        # as an ALICE from before the move left it: signed in, its tokens sealed for the address of then
        old = at("https://other.example", crypto.DeviceKeys.generate())
        old.url = was
        secret, _ = old.new_totp()
        old.sign_up(f"ada{n}", PASSWORD, secret, server.code(secret))
        old.put("devices", "k", b"v")
        assert json.loads((tmp_path / f"{n}.json").read_text())["url"] == was
        moved = at(was, old.keys)
        assert moved.url == cl.DEFAULT_SERVER and moved.signed_in and moved._tokens == old._tokens
        assert (moved.account, moved.state, moved._server, moved._pin, moved._vault_pins) == (
            old.account, old.state, old._server, old._pin, old._vault_pins)
        assert moved.get("devices", "k") == b"v"
        assert json.loads((tmp_path / f"{n}.json").read_text())["url"] == cl.DEFAULT_SERVER
        again = at(cl.DEFAULT_SERVER, old.keys)
        assert again.signed_in and again.get("devices", "k") == b"v"
        # a code shown at the address of then is read here, and one shown here names the new address
        text = again.invite()["text"]
        assert "s=https%3A%2F%2Falicelabs.app%2Faccount&" in text
        tablet = at(cl.DEFAULT_SERVER, crypto.DeviceKeys.generate(), tmp_path / f"tablet{n}.json")
        shown_then = text.replace("https%3A%2F%2Falicelabs.app%2Faccount", was.replace(":", "%3A").replace("/", "%2F"))
        assert was not in text and shown_then != text and tablet.join(shown_then) == "pending"
        reader = at("https://other.example", crypto.DeviceKeys.generate(), tmp_path / f"reader{n}.json")
        reader.url = "https://alicelabs.app/account"  # an older ALICE takes the address as it stands
        assert reader.join(again.invite()["text"]) == "pending"


def test_what_a_person_types_for_a_server(monkeypatch):
    for text in ("alicelabs.app", "Alicelabs.app", " https://alicelabs.app/ ", "https://alicelabs.app:443", "alicelabs.app/account",
                 "https://alicelabs.app/account/", "https://alicelabs.app/lumiere", "https://account.alicelabs.app",
                 "account.alicelabs.app/account", *cl.FORMER_SERVERS):
        assert cl.typed(text) == cl.DEFAULT_SERVER, text
    for text, url in {"https://alice.example.com": "https://alice.example.com", "alice.example.com": "https://alice.example.com",
                      "alice.example.com:8443/x/": "https://alice.example.com:8443/x", "http://127.0.0.1:99": "http://127.0.0.1:99",
                      "https://alicelabs.app.example.com": "https://alicelabs.app.example.com",
                      "https://alicelabs.app:8443": "https://alicelabs.app:8443"}.items():
        assert cl.typed(text) == url, text
    for text in ("", "alice", "my server", "http://alicelabs.app", "ftp://alicelabs.app", "https://", "https://[", "https://u:p@alicelabs.app"):
        with pytest.raises(cl.AccountClientError):
            cl.typed(text)
    assert cl.today("") == "" and cl.today("None") == "None" and cl.today("https://[") == "https://["
    for env in ("https://alicelabs.app", "https://account.alicelabs.app/", ""):
        monkeypatch.setenv("ALICE_ACCOUNT_SERVER", env)
        assert cl.default_server() == cl.DEFAULT_SERVER
    monkeypatch.setenv("ALICE_ACCOUNT_SERVER", "https://alice.example/")
    assert cl.default_server() == "https://alice.example"


def test_a_server_under_a_path_gets_every_call_there_signed_without_it(server, tmp_path):
    under = Under(server.api.handle)
    try:
        pc = cl.AccountClient(under.url, crypto.DeviceKeys.generate(), "pc", "pc", clock=server.clock, path=tmp_path / "s.json")
        secret, _ = pc.new_totp()
        pc.sign_up("ada", PASSWORD, secret, server.code(secret))  # each of these is refused when the proof covers another path
        pc.put("cloud", "k", b"v")
        assert pc.get("cloud", "k") == b"v" and [d["id"] for d in pc.devices()] == [pc.keys.device_id]
        server.clock.now += st.ACCESS_TTL + 1
        assert pc.account_info() and "/account/v1/refresh" in under.paths
        status, _answer = pc.app("GET", "sessions")
        assert status != 401 and under.paths[-1] == "/account/v1/app/api/v1/sessions"
        assert all(p.startswith("/account/v1/") for p in under.paths)
    finally:
        under.close()


def test_the_page_is_named_from_the_servers_name_and_only_by_a_plain_path(server, tmp_path):
    answer = {"link": "abcdefgh1234", "path": "/account/signin", "ends": 1}
    pc = device(server, tmp_path, "pc", "pc")
    real = pc._call
    pc._call = lambda m, path, h, b: (200, dict(answer)) if path == "/v1/link/begin" else real(m, path, h, b)
    for url in (cl.DEFAULT_SERVER, "https://alicelabs.app"):
        pc.url = url
        assert pc.begin_link(5123)["url"] == "https://alicelabs.app/account/signin#abcdefgh1234"
    pc.url = "https://alice.example:8443"
    assert pc.begin_link(5123)["url"] == "https://alice.example:8443/account/signin#abcdefgh1234"
    answer["path"] = "/account"  # a server from before the page had an address of its own
    assert pc.begin_link(5123)["url"] == "https://alice.example:8443/account#abcdefgh1234"
    for bad in ("", "account", "//evil.example", "/account//x", "/account/", "https://evil.example/account", "/a@b", "/a?x=1", "/a#b",
                "/a\n", None, 5):
        answer["path"] = bad
        with pytest.raises(cl.AccountClientError, match="unexpected"):
            pc.begin_link(5123)
    answer.update(path="/account", link="x y")
    with pytest.raises(cl.AccountClientError, match="unexpected"):
        pc.begin_link(5123)


def test_a_site_without_the_account_server_ends_no_sign_in(server, tmp_path):
    """ALICE was updated before the server: only the site, or nothing, answers at the new address."""
    under = Under(server.api.handle, base="/elsewhere")
    try:
        phone, _, _ = sign_up(server, tmp_path)
        phone._call, phone.url = cl.http_transport(under.origin + "/account"), under.origin + "/account"
        phone._save()
        saved = (tmp_path / "phone" / "session.json").read_text()
        for call in (phone.devices, phone.account_info, phone.passkeys, phone.begin_link, phone._refresh, phone.refresh_state):
            with pytest.raises(cl.AccountClientError, match="Can't reach the account server") as e:
                call()
            assert e.value.status == 0  # not "this server is old", and not "signed out"
        phone._call = lambda *_: (403, {})  # something between that refuses everything
        with pytest.raises(cl.AccountClientError, match="Can't reach"):
            phone._refresh()
        assert phone.signed_in and (tmp_path / "phone" / "session.json").read_text() == saved
        phone._call = server.transport  # the server is there now
        assert len(phone.devices()) == 1
    finally:
        under.close()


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


@pytest.mark.parametrize("after", [1, st.REFRESH_GRACE + 1, st.ACCESS_TTL + 1])
def test_two_processes_on_one_session_file_stay_signed_in(server, tmp_path, after):
    first, _, _ = sign_up(server, tmp_path)
    second = device(server, tmp_path, "phone", keys=first.keys)  # holds the same tokens, from the same file
    server.clock.now += st.ACCESS_TTL + 1
    assert first.devices()
    server.clock.now += after
    assert second.devices()  # its refresh token was already used by the first one
    server.clock.now += st.ACCESS_TTL + 1
    assert first.devices() and second.devices()
    assert device(server, tmp_path, "phone", keys=first.keys).signed_in


def test_a_refusal_does_not_wipe_the_tokens_another_process_just_got(server, tmp_path):
    first, _, _ = sign_up(server, tmp_path)
    second = device(server, tmp_path, "phone", keys=first.keys)
    send, newer = second._call, {}

    def overtaken(method, path, headers, body):
        if path == "/v1/refresh" and not newer:  # the other one refreshes while this request is on its way
            server.clock.now += 1
            assert first._refresh_now()
            newer.update(first._tokens)
            server.clock.now += st.REFRESH_GRACE + 1
            return 401, {"error": "Sign in again."}
        return send(method, path, headers, body)

    second._call = overtaken
    server.clock.now += st.ACCESS_TTL + 1
    assert second._refresh_now()
    assert second._tokens == newer
    assert device(server, tmp_path, "phone", keys=first.keys)._tokens == newer
