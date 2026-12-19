"""A device that signed in but isn't approved yet sees only what it needs to get approved (#1281)."""

from __future__ import annotations

from alice.account import devicelog as dl
import pytest

from tests.test_account_api import PASSWORD, Client, Server, signup
from tests.test_account_api import fast_argon  # noqa: F401 (autouse fixture)


@pytest.fixture
def server(tmp_path):
    s = Server(tmp_path)
    yield s
    s.store.close()


def _pending(server, phone, secret):
    laptop = Client(server, kind="desktop", name="Laptop")
    laptop.address = "5.6.7.8"
    body = laptop.ok("POST", "/v1/signin", {"name": "hayat", "password": PASSWORD, "totp_code": laptop.code(secret),
                                            **laptop.device_fields()}, auth=False)
    laptop.tokens = body["tokens"]
    assert body["device"]["state"] == "pending"
    return laptop


def test_a_pending_device_cant_read_the_sign_ins(server):
    phone = Client(server)
    account, secret = signup(server, phone)
    laptop = _pending(server, phone, secret)
    status, body = laptop.call("GET", "/v1/signins")
    assert status == 403
    assert "1.2.3.4" not in str(body)
    assert {s["address"] for s in phone.ok("GET", "/v1/signins")["signins"]} == {"1.2.3.4", "5.6.7.8"}


def test_a_pending_device_sees_only_itself_in_the_device_list(server):
    phone = Client(server)
    account, secret = signup(server, phone)
    laptop = _pending(server, phone, secret)
    listed = laptop.ok("GET", "/v1/devices")["devices"]
    assert [(d["id"], d["state"], d["name"]) for d in listed] == [(laptop.keys.device_id, "pending", "Laptop")]
    assert {d["id"] for d in phone.ok("GET", "/v1/devices")["devices"]} == {phone.keys.device_id,
                                                                            laptop.keys.device_id}


def test_once_approved_the_device_sees_the_whole_account(server):
    phone = Client(server)
    account, secret = signup(server, phone)
    phone.ok("POST", "/v1/log/start", {"record": dl.root(account, phone.keys, "phone")})
    laptop = _pending(server, phone, secret)
    code = laptop.ok("POST", "/v1/devices/code")["code"]
    state = dl.replay(account, laptop.ok("GET", "/v1/log")["log"])  # the recovery path needs the log, too
    add = dl.make(state, phone.keys, phone.keys.device_id, "add", laptop.keys.device_id, laptop.keys.public, "desktop")
    phone.ok("POST", "/v1/devices/approve", {"device": laptop.keys.device_id, "code": code, "record": add})
    assert len(laptop.ok("GET", "/v1/devices")["devices"]) == 2
    assert laptop.ok("GET", "/v1/signins")["signins"]


def test_the_device_log_holds_no_names_or_addresses(server):
    phone = Client(server)
    account, secret = signup(server, phone)
    phone.ok("POST", "/v1/log/start", {"record": dl.root(account, phone.keys, "phone")})
    laptop = _pending(server, phone, secret)
    text = str(laptop.ok("GET", "/v1/log")["log"])
    assert "Phone" not in text and "1.2.3.4" not in text
