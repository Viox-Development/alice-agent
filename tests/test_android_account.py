"""The Android app's account (android/.../account/*.java) against the real account server, with this PC's client beside it:
sign in through the page, make a new account, let each other in with a QR code, the recovery code, starting over.

Needs the Java compiled, so it runs only where ALICE_ANDROID_TEST_CLASSPATH names the classes and jars (the same as
tests/test_account_java.py). What the two sides must agree on byte for byte is checked everywhere, with the vectors there."""

from __future__ import annotations

import json
import os
import re
import subprocess
import threading

import pytest

from tests.test_account_client import device, fast_argon  # noqa: F401 (autouse fixture)
from tests.test_account_link import Page, Server, by_mail

CLASSPATH = os.environ.get("ALICE_ANDROID_TEST_CLASSPATH", "")
java = pytest.mark.skipif(not CLASSPATH, reason="needs the Android account code compiled: ALICE_ANDROID_TEST_CLASSPATH")


class Phone:
    def __init__(self, url):
        self.url = url
        self.run = subprocess.Popen(["java", "-cp", CLASSPATH, "com.hayatexe.alice.account.PhoneDoor"], stdin=subprocess.PIPE,
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")

    def __call__(self, what, **fields):
        assert self.run.stdin and self.run.stdout and self.run.stderr
        self.run.stdin.write(json.dumps({"do": what, "url": self.url, **fields}) + "\n")
        self.run.stdin.flush()
        line = self.run.stdout.readline()
        assert line, self.run.stderr.read()
        return json.loads(line)


@pytest.fixture
def world(tmp_path, monkeypatch):
    """(server, phone(), pc(name)): a real HTTP server on this machine, on the real clock."""
    import time

    from alice.account import api

    server = Server(tmp_path)
    monkeypatch.setattr(server.store, "_clock", time.time)
    monkeypatch.setattr(server.api, "_clock", time.time)
    httpd = api.make_server(server.api, port=0)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{httpd.server_address[1]}"
    phones: list[Phone] = []

    def phone():
        phones.append(Phone(url))
        return phones[-1]

    def pc(name="pc"):
        c = device(server, tmp_path, name, "pc")
        c._clock = time.time
        c.url = url  # its QR codes name the address the phone uses
        return c

    yield server, phone, pc
    for p in phones:
        p.run.kill()
    httpd.shutdown()
    httpd.server_close()
    server.store.close()


def by_page(server, phone, address, mode="signin"):
    """The phone's sign-in in the browser, with a mailed code. Returns what the phone says after coming back."""
    begun = phone("begin", mode=mode)
    assert re.fullmatch(re.escape(phone.url) + r"/account#[\w-]+", begun["url"]), begun
    page = Page(server, begun)
    page.call("open")
    assert phone("state", link=begun["link"]) == {"state": "opened"}
    page.call("email", email=address)
    out = page.call("email/code", code=server.post.code(address))
    if out["next"] == "create":
        out = page.call("create")
    server.post.sent.clear()
    assert out["back"].startswith("alice://linked?")
    return phone("finish", back=out["back"])


@java
def test_a_phone_alone_makes_an_account_and_lets_a_computer_in(world):
    server, phone, pc = world
    a = phone()
    assert by_page(server, a, "ada@example.com") == {"added": "", "state": "approved"}
    recovery = a("set_up")["recovery"]
    assert len(recovery.replace("-", "")) == 55 and a("set_up") == {"recovery": ""}
    computer = pc()
    assert by_mail(server, computer) == {"state": "pending", "new": False}
    shown = computer.approval_text()
    wrong = shown["text"].replace(shown["fingerprint"][:4], "AAAA" if shown["fingerprint"][:4] != "AAAA" else "BBBB")
    assert a("let_in", text=wrong)["code"] == "fingerprint"
    assert a("let_in", text=shown["text"]) == {"name": "pc", "kind": "pc"}
    assert computer.refresh_state() == "approved"
    computer.put("devices", "k", b"v")  # the PC takes the phone's signed keys, and both open one vault
    assert computer.get("devices", "k") == b"v"
    assert a("fingerprint")["fingerprint"] == computer.account_fingerprint()
    assert a("let_in", text=shown["text"])["code"] == "not_waiting"


@java
def test_a_phone_joins_with_the_computers_code_and_can_pass_the_keys_on(world):
    server, phone, pc = world
    first = pc()
    by_mail(server, first)
    first.set_up()
    a = phone()
    invite = first.invite()
    joined = a("join", text=invite["text"])
    assert joined["state"] == "pending"
    found = first.joined(invite["key"])
    assert found["name"] == "Test phone" and found["code"] == joined["code"]  # the screen kept the note's code
    first.approve(found["id"], found["code"], found["fingerprint"])
    assert a("refresh") == {"state": "approved"}
    second = pc("second")
    by_mail(server, second)
    assert a("let_in", text=second.approval_text()["text"])["name"] == "second"
    assert second.refresh_state() == "approved"
    first.put("cloud", "k", b"v")
    assert second.get("cloud", "k") == b"v"
    assert a("join", text=invite["text"])["code"] == "gone"  # once


@java
def test_the_recovery_code_and_a_new_one(world):
    server, phone, pc = world
    first = pc()
    by_mail(server, first)
    code = first.set_up()
    a = phone()
    assert by_page(server, a, "ada@example.com")["state"] == "pending"
    assert a("recover", recovery="A" * 55)["code"] == "recovery"
    assert a("recover", recovery=code.lower().replace("-", " ")) == {"state": "approved"}
    fresh = a("new_recovery")["recovery"]
    b = phone()
    by_page(server, b, "ada@example.com")
    assert b("recover", recovery=code)["code"] == "recovery_other"
    assert b("recover", recovery=fresh) == {"state": "approved"}


@java
def test_another_way_starting_over_and_deleting(world):
    server, phone, pc = world
    first = pc()
    by_mail(server, first)
    first.set_up()
    a = phone()
    by_page(server, a, "ada@example.com")
    assert a("info")["info"]["state"] == "pending"
    a("ask_reset")
    assert first.account_info()["reset"]["device"] != first.keys.device_id
    assert "error" in a("start_over")
    with server.store._tx() as db:
        db.execute("UPDATE resets SET at = at - ?", (8 * 24 * 3600,))  # the week goes by
    done = a("start_over")
    assert done["state"] == "approved" and done["recovery"], done
    assert by_page(server, a, "work@example.com", "add")["added"] == "email"
    ways = a("info")["info"]["ways"]["identities"]
    assert len(ways) == 2
    assert a("remove_way", kind="email", id=ways[0]["id"]) == {}
    assert a("delete") == {"signed_in": False}
    assert server.store.account_count() == 0
