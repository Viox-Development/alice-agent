"""ALICE in the browser: what one account's ALICE may do to everybody else on the server, when somebody has taken her over
or runs a program of their own in her place. Everything she says about herself is hers to make up."""

from __future__ import annotations

import socket
import sys
import threading
import time
from types import SimpleNamespace as NS

import pytest

from alice.account import plans, push, webapps
from tests.test_account_client import device, fast_argon  # noqa: F401 (autouse fixture)
from tests.test_account_web import HER, Browser, Site, unix, until

# How she answers what the account server itself asks: as the file `mode` in her home says.
HOSTILE = HER.replace('        if p == "/api/hello"', '''        mode = open(here + "/mode").read() if os.path.exists(here + "/mode") else ""
        if mode and p in ("/api/hello", "/api/web/idle"):
            if mode == "drip":
                self.send_response(200); self.end_headers()
                try:
                    for _i in range(1000): self.wfile.write(b" "); self.wfile.flush(); time.sleep(0.1)
                except OSError: pass
                return
            return self.say({"deep": b"[" * 50000, "large": b"[" + b"[]," * 1300000 + b"[]]",
                             "number": b'{"busy": false, "due": -1' + b"0" * 400 + b"}"}[mode])
        if p == "/api/hello"''', 1)


def hostile(account, root, path, token, lang):
    _command, env = webapps.process_command(account, root, path, token, lang)
    return [sys.executable, "-c", HOSTILE, str(path)], env


@pytest.fixture
def two(tmp_path):
    """The bad one, whose ALICE runs, and somebody else, in a server with one place."""
    site = Site(tmp_path, launch=hostile, running=1)
    bad, good = Browser(site).sign_in("bad@example.com"), Browser(site).sign_in("good@example.com")
    assert bad.get("/api/state")[0] == 200
    app = site.web.apps._apps[bad.session.account]
    assert until(lambda: not app.uses)
    yield site, bad, good, app
    site.close()


def mode(site, browser, what):
    (webapps.home(browser.session.account, site.root) / "mode").write_text(what)


@unix
@pytest.mark.parametrize("what", ["deep", "number", "drip", "large"])
def test_what_she_says_of_her_work_never_stops_the_server_s_own(two, monkeypatch, what):
    site, bad, good, app = two
    monkeypatch.setattr(webapps, "ASKED", 1.0)
    mode(site, bad, what)
    app.last -= webapps.LONGEST + 1  # she may say that she works on, but not for longer than this
    began = time.monotonic()
    looked = threading.Thread(target=site.web.apps.look, daemon=True)
    looked.start()
    looked.join(8)
    assert not looked.is_alive() and time.monotonic() - began < 8  # it goes on to the next account
    assert app.account not in site.web.apps.running()  # and she is stopped like any other


@unix
@pytest.mark.parametrize("what", ["deep", "number", "drip"])
def test_she_can_t_keep_her_place_by_the_way_she_answers(two, monkeypatch, what):
    site, bad, good, app = two
    monkeypatch.setattr(webapps, "ASKED", 1.0)
    mode(site, bad, what)
    app.last -= webapps.LONGEST + 1
    came: list[int] = []
    asks = threading.Thread(target=lambda: came.append(good.get("/api/state")[0]), daemon=True)
    asks.start()
    asks.join(12)
    assert came == [200]


@unix
def test_a_page_never_waits_long_for_what_she_says_of_her_language(two, monkeypatch):
    site, bad, _good, app = two
    mode(site, bad, "drip")
    began = time.monotonic()
    assert site.web.apps.language(app.account) == "" and time.monotonic() - began < 6


def test_a_time_that_is_no_time():
    now = 1_000_000.0
    assert plans.bounded(-10**400, now) == now and plans.bounded(10**400, now) is None and plans.bounded(float("nan"), now) is None


@unix
def test_her_events_can_t_keep_the_server_busy(monkeypatch):
    """What she sends without end is read at a pace; every other account waits for the same process."""
    near, far = socket.socketpair()
    monkeypatch.setattr(webapps, "connect", lambda _path: near)
    monkeypatch.setattr(webapps, "send_head", lambda *_a: None)
    lines: list[bytes] = []
    monkeypatch.setattr(push._Watch, "_line", lambda _self, line: lines.append(line))

    def flood():
        try:
            far.sendall(b"HTTP/1.0 200 OK\r\n\r\n")
            while True:
                far.sendall(b"\n" * 65536)
        except OSError:
            pass  # the other end was closed
    threading.Thread(target=flood, daemon=True).start()
    watch = push._Watch(NS(tell=None), "a", NS(path=None, token=""))
    time.sleep(1.0)
    watch.end()
    watch.thread.join(5)
    far.close()
    assert 0 < len(lines) <= 65536 * 1.5 / watch.PAUSE and not watch.thread.is_alive()


def test_a_push_is_short_and_plain_or_isn_t_read():
    told: list[object] = []
    watch = push._Watch.__new__(push._Watch)
    watch.push, watch.account, watch.over, watch.sent = NS(tell=lambda _a, what: told.append(what)), "a", False, push.deque(maxlen=20)
    for line in (b'"title": "x", "more": ' + b"[" * 9000, b'"title": "x", "more": "' + b"x" * 20_000 + b'"}'):
        watch._line(b'data: {"type": "push", ' + line)
    assert told == []
    watch._line(b'data: {"type": "push", "title": "x"}')
    assert len(told) == 1
