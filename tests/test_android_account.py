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
import time
from pathlib import Path

import pytest

from alice.account import passwords as pw
from tests.test_account_client import PASSWORD, SECRET, Under, device, fast_argon  # noqa: F401 (autouse fixture)
from tests.test_account_link import Page, Server, by_mail

CLASSPATH = os.environ.get("ALICE_ANDROID_TEST_CLASSPATH", "")
java = pytest.mark.skipif(not CLASSPATH, reason="needs the Android account code compiled: ALICE_ANDROID_TEST_CLASSPATH")


def test_both_languages_say_the_same_things_in_everyday_words():
    names = {}
    for folder in ("values", "values-tr"):
        text = (Path(__file__).parents[1] / "android/app/src/main/res" / folder / "strings.xml").read_text(encoding="utf-8")
        names[folder] = dict(re.findall(r'<string name="(\w+)"[^>]*>(.*?)</string>', text, re.S))
    assert names["values"].keys() == names["values-tr"].keys()
    for name, said in names["values-tr"].items():
        assert not re.search(r"e-posta|[Şş]ifre(?!li)", said, re.I), name  # "mail" and "parola", as everywhere in ALICE
        assert said.count("%") == names["values"][name].count("%"), name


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
    assert re.fullmatch(r"http://127\.0\.0\.1:\d+/account(/signin)?#[\w-]+", begun["url"]), begun
    page = Page(server, begun)
    page.call("open")
    assert phone("state", link=begun["link"]) == {"state": "opened"}
    page.call("email", email=address)
    out = page.call("email/code", code=server.post.code(address))
    if out["next"] == "create":
        out = page.call("create")
    server.post.sent.clear()
    assert out["back"].startswith("alice://linked?")
    assert phone("state", link=begun["link"]) == {"state": "done"}  # from here the screen counts the seconds to the code
    answer = phone("finish", back=out["back"])
    assert phone("state", link=begun["link"])["code"] == "gone"
    return answer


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
def test_a_server_under_a_path_of_its_name(world):
    """https://alicelabs.app/account: the calls go under it, what is signed doesn't name it, the page counts from the name."""
    server, phone, pc = world
    under = Under(server.api.handle)
    try:
        a = phone()
        a.url = under.url
        assert by_page(server, a, "ada@example.com") == {"added": "", "state": "approved"}
        assert a("set_up")["recovery"]
        assert under.paths and all(p.startswith("/account/v1/") for p in under.paths)
        assert json.loads(a("saved")["saved"])["url"] == under.url
        computer = pc()
        computer.url = under.url
        by_mail(server, computer)
        a("let_in", text=computer.approval_text()["text"])
        assert computer.refresh_state() == "approved"
        b = phone()
        b.url = under.url
        assert b("join", text=computer.invite()["text"])["state"] == "pending"
    finally:
        under.close()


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
    shown = second.approval_text()["text"]
    assert a("let_in", text=shown)["code"] == "confirm"  # it came in with a code: nobody proved yet who holds it
    by_page(server, a, "ada@example.com", "confirm")
    assert a("let_in", text=shown)["name"] == "second"
    assert second.refresh_state() == "approved"
    first.put("cloud", "k", b"v")
    assert second.get("cloud", "k") == b"v"
    assert a("join", text=invite["text"])["code"] == "gone"  # once


@java
def test_an_account_without_an_address_gets_one_from_the_phone(world):
    server, phone, pc = world
    now = lambda: pw.totp_at(SECRET, int(time.time() // pw.TOTP_STEP) + 1)  # noqa: E731 - a code works once: the next one
    old = pc()  # an account with a name and a password, from before there were addresses
    old.sign_up("ada", PASSWORD, SECRET, pw.totp_at(SECRET, int(time.time() // pw.TOTP_STEP)), server.store.make_invite())
    a = phone()
    joined(server, old, a)
    assert a("info")["info"]["ways"]["identities"] == []  # what makes the phone's screen ask
    assert a("begin", mode="add")["code"] == "confirm"  # not without proof of who holds the phone
    begun = a("begin", mode="confirm")
    page = Page(server, begun)
    page.call("open")
    assert a("finish", back=page.call("password", name="ada", password=PASSWORD, totp_code=now())["back"])["state"] == "approved"
    assert by_page(server, a, "ada@example.com", "add")["added"] == "email"
    assert by_mail(server, pc("new")) == {"state": "pending", "new": False}  # the address opens the same account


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
        db.execute("UPDATE devices SET last_seen = last_seen - ?", (8 * 24 * 3600,))  # and no other device is used in it
    done = a("start_over")
    assert done["state"] == "approved" and done["recovery"], done
    assert by_page(server, a, "work@example.com", "add")["added"] == "email"
    ways = a("info")["info"]["ways"]["identities"]
    assert len(ways) == 2
    assert a("remove_way", kind="email", id=ways[0]["id"]) == {}
    assert a("delete") == {"signed_in": False}
    assert server.store.account_count() == 0


def joined(server, first, a):
    """Phone a in the account of PC first, with first's code and yes."""
    invite = first.invite()
    a("join", text=invite["text"])
    found = first.joined(invite["key"])
    first.approve(found["id"], found["code"], found["fingerprint"])
    assert a("refresh") == {"state": "approved"}


def unsign(server):
    with server.store._tx() as db:
        db.execute("UPDATE vault_keys SET proof = NULL")  # as an ALICE or a server from before the signatures leaves them


@java
def test_keys_left_unsigned_are_signed_once_more(world):
    server, phone, pc = world
    first = pc()
    by_mail(server, first)
    first.set_up()
    a = phone()
    joined(server, first, a)
    by_page(server, a, "ada@example.com", "confirm")
    assert "recovery" in a("new_recovery")  # the phone has taken its keys
    second = pc("second")
    by_mail(server, second)
    a("let_in", text=second.approval_text()["text"])
    second.refresh_state()
    unsign(server)
    with pytest.raises(Exception, match="isn't signed"):
        second.put("devices", "k", b"v")
    assert a("give_again") == {}
    second.put("devices", "k", b"v")
    unsign(server)
    a("give_again")  # once for the same keys and devices
    with server.store._lock:
        assert server.store._db.execute("SELECT COUNT(*) FROM vault_keys WHERE proof IS NOT NULL").fetchone()[0] == 0


@java
def test_a_phone_that_cant_open_the_vaults_lets_nobody_in(world):
    server, phone, pc = world
    first = pc()
    by_mail(server, first)
    first.set_up()
    a = phone()
    joined(server, first, a)
    unsign(server)
    second = pc("second")
    by_mail(server, second)
    assert "isn't signed" in a("let_in", text=second.approval_text()["text"])["error"]
    assert second.refresh_state() == "pending"


@java
def test_signed_out_the_phone_remembers_the_server_and_the_account(world):
    server, phone, pc = world
    a = phone()
    by_page(server, a, "ada@example.com")
    a("set_up")
    before = json.loads(a("saved")["saved"])
    assert a("sign_out") == {"signed_in": False}
    after = json.loads(a("saved")["saved"])
    assert after["tokens"] == "" and after["log"] == before["log"] and after["vaults"] == before["vaults"] and after["server"]
    assert by_page(server, a, "ada@example.com")["state"] == "approved"


@java
def test_a_removed_phone_comes_back_with_new_keys(world):
    server, phone, pc = world
    first = pc()
    by_mail(server, first)
    first.set_up()
    a = phone()
    joined(server, first, a)
    old = json.loads(a("saved")["saved"])
    first.revoke(old["device"])
    assert by_page(server, a, "ada@example.com")["code"] == "device_keys"
    a("new_keys")
    assert by_page(server, a, "ada@example.com")["state"] == "pending"
    now = json.loads(a("saved")["saved"])
    assert now["device"] != old["device"] and now["server"] == old["server"]


@java
def test_a_code_that_names_another_account_or_none(world):
    server, phone, pc = world
    first, other = pc(), pc("other")
    by_mail(server, first)
    first.set_up()
    by_mail(server, other, "eve@example.com")
    other.set_up()
    a = phone()
    good, evil = first.invite(), other.invite()
    root = re.search(r"&r=([\w-]+)", good["text"])[1]
    assert a("join", text=re.sub(r"&r=[\w-]+", "&r=" + root, evil["text"]))["code"] == "other_account"  # the server swapped it
    assert json.loads(a("saved")["saved"])["tokens"] == "" and other.joined(evil["key"]) is None
    a("new_keys")  # its keys belong to the other account now
    assert a("join", text=good["text"])["state"] == "pending"


@java
def test_a_server_from_before_the_account_page(world, monkeypatch):
    server, phone, pc = world
    a = phone()
    by_page(server, a, "ada@example.com")
    a("set_up")
    routes = server.api._routes()
    del routes[("GET", "/v1/account")]
    monkeypatch.setattr(server.api, "_routes", lambda: routes)
    assert a("info")["info"] == {"old": True}


@java
def test_letting_in_long_after_the_sign_in_asks_who_it_is_first(world):
    server, phone, pc = world
    a = phone()
    by_page(server, a, "ada@example.com")
    a("set_up")
    second = pc("second")
    by_mail(server, second)
    with server.store._tx() as db:
        db.execute("UPDATE signins SET at = at - 7200")
    shown = second.approval_text()["text"]
    assert a("let_in", text=shown)["code"] == "confirm" and a("new_recovery")["code"] == "confirm"
    assert second.refresh_state() == "pending"
    by_page(server, a, "ada@example.com", "confirm")
    assert a("let_in", text=shown)["name"] == "second" and second.refresh_state() == "approved"
