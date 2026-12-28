"""The key in front of ALICE's own browsers. The browser is a small program that speaks DevTools over the real pipe, so
starting it, the pipe's ends and the WebSockets are the real ones on every system; no Chromium is started."""

from __future__ import annotations

import json
import sys
import time
from types import SimpleNamespace

import pytest
from websockets.exceptions import ConnectionClosed, InvalidStatus
from websockets.sync.client import connect

from alice.app import cdp_pipe
from alice.tools import browser as br

FAKE = r'''
import json, os, sys
r, w = 3, 4
for a in sys.argv:
    if a.startswith("--remote-debugging-io-pipes="):
        import msvcrt
        r, w = (msvcrt.open_osfhandle(int(n), f) for n, f in zip(a.split("=")[1].split(","), (os.O_RDONLY, 0)))
tabs, sessions, buf, n = {"A": "https://a.test/"}, {}, b"", 0
def out(m, sid=None):
    os.write(w, json.dumps({**m, **({"sessionId": sid} if sid else {})}, separators=(",", ":")).encode() + b"\0")
def event(method, params, sid=None):
    out({"method": method, "params": params}, sid)
while chunk := os.read(r, 65536):
    *whole, buf = (buf + chunk).split(b"\0")
    for raw in whole:
        m = json.loads(raw); p = m.get("params") or {}; sid = m.get("sessionId"); what = m["method"]; res = {}
        if "--deaf" in sys.argv:
            continue
        if what == "Target.setDiscoverTargets":
            event("Target.targetCreated", {"targetInfo": {"targetId": "A"}})
        elif what in ("Target.attachToBrowserTarget", "Target.attachToTarget"):
            n += 1; res = {"sessionId": f"S{n}"}; sessions[f"S{n}"] = p.get("targetId")
        elif what == "Target.getTargets":
            res = {"targetInfos": [{"targetId": t, "type": "page", "title": "", "url": u} for t, u in tabs.items()]}
        elif what == "Target.createTarget":
            res = {"targetId": f"N{len(tabs)}"}; tabs[res["targetId"]] = p["url"]
            event("Target.targetCreated", {"targetInfo": {"targetId": res["targetId"]}})
        elif what == "Target.closeTarget":
            tabs.pop(p["targetId"])
            for s in [s for s, t in sessions.items() if t == p["targetId"]]:
                event("Target.detachedFromTarget", {"sessionId": s, "targetId": p["targetId"]})
            event("Target.targetDestroyed", {"targetId": p["targetId"]})
        elif what == "Tell":
            event("Told", p, sid)
        elif what == "Die":
            sys.exit()
        elif what == "Fail":
            out({"error": {"message": "no"}, "id": m["id"]}, sid); continue  # another order than usual
        else:
            res = {"echo": p, "session": sid}
        out({"id": m["id"], "result": res}, sid)
'''


@pytest.fixture
def program(tmp_path):
    f = tmp_path / "browser.py"
    f.write_text(FAKE, encoding="utf-8")
    return [sys.executable, str(f), "about:blank"]


@pytest.fixture
def browser(program):
    b = cdp_pipe.Browser(program, wait=30)
    yield b
    b.close()
    b.proc.wait(10)


def _ask(ws, number, method, params=None, **more):
    ws.send(json.dumps({"id": number, "method": method, "params": params or {}, **more}))
    return json.loads(ws.recv(timeout=10))


def test_the_websocket_opens_only_with_the_key(browser):
    right = cdp_pipe.headers(browser.endpoint)
    for sent in ({}, {cdp_pipe.KEY_HEADER: "guess"}, {**right, "Origin": "http://a.test"}):
        with pytest.raises(InvalidStatus, match="403"):
            connect(browser.endpoint, additional_headers=sent)
    connect(browser.endpoint, additional_headers=right).close()
    odd = SimpleNamespace(headers={cdp_pipe.KEY_HEADER: "\udcc5"})  # what the server makes of a byte that isn't text
    assert browser._check(SimpleNamespace(respond=lambda status, text: status), odd) == 403
    assert right[cdp_pipe.KEY_HEADER] not in browser.endpoint + str(browser.http("/json/list")) + str(browser.proc.args)
    assert not any("debugging-port" in a for a in browser.proc.args)


def test_the_agents_session_takes_the_address_and_only_these_get_a_key(browser):
    assert br.user_browser_endpoint(browser.endpoint) == browser.endpoint
    assert cdp_pipe.headers("http://127.0.0.1:1") == cdp_pipe.headers("ws://x:port/") == {}


def test_clients_with_the_same_numbers_get_their_own_answers_and_events(browser):
    a, b = cdp_pipe.connect(browser.endpoint), cdp_pipe.connect(browser.endpoint)
    assert _ask(a, 1, "X", {"who": "a"})["result"]["echo"] == {"who": "a"}
    first, second = _ask(a, 7, "X"), _ask(b, 7, "X")
    assert first["id"] == second["id"] == 7 and first["result"]["session"] != second["result"]["session"]
    assert "sessionId" not in first  # its own session is the whole connection to it
    assert _ask(a, 8, "Tell", {"text": "sessionId"}) == {"method": "Told", "params": {"text": "sessionId"}}
    assert json.loads(a.recv(timeout=10)) == {"id": 8, "result": {}}
    assert _ask(b, 9, "Fail") == {"id": 9, "error": {"message": "no"}}  # and nothing of a's came here
    tab = _ask(a, 10, "Target.attachToTarget", {"targetId": "A"})["result"]["sessionId"]
    told = _ask(a, 11, "Tell", sessionId=tab)
    assert told["method"] == "Told" and told["sessionId"] == tab  # a tab's session keeps its name
    a.close()
    b.close()


def test_the_list_of_tabs_has_the_last_used_first(browser):
    def order():
        return [t["id"] for t in browser.http("/json/list")]

    new = browser.http("/json/new?http://b.test/?q=%C5%9F")
    assert new["url"] == "http://b.test/?q=ş" and order() == [new["id"], "A"]
    browser.http("/json/activate/A")
    assert order() == ["A", new["id"]]
    ws = cdp_pipe.connect(new["webSocketDebuggerUrl"])
    _ask(ws, 1, "Page.bringToFront")  # what Playwright does
    assert order() == [new["id"], "A"]
    browser.http(f"/json/close/{new['id']}")
    with pytest.raises(ConnectionClosed):  # a closed tab's connection ends, as it does with a port
        ws.recv(timeout=10)
    assert order() == ["A"] and browser.http("/json/version")["Browser"] == ""


def test_a_browser_that_dies_ends_every_connection(browser):
    ws = cdp_pipe.connect(browser.endpoint)
    with pytest.raises(OSError, match="closed"):
        browser.command("Die", timeout=10)
    with pytest.raises(ConnectionClosed):
        ws.recv(timeout=10)
    with pytest.raises(OSError):
        browser.http("/json/list")
    assert cdp_pipe.headers(browser.endpoint) == {} and browser.proc.wait(10) == 0


def test_the_browser_ends_when_the_pipe_is_let_go(program):
    b = cdp_pipe.Browser(program, wait=30)
    b.close()
    assert b.proc.wait(10) == 0


def test_a_program_that_cannot_start_says_why(tmp_path):
    if sys.platform != "win32":
        pytest.skip("there a small program starts first, and becomes the browser")
    with pytest.raises(FileNotFoundError):
        cdp_pipe.Browser([str(tmp_path / "gone.exe"), "about:blank"])


def test_a_browser_that_never_answers_is_ended(program, monkeypatch):
    made = []
    start = cdp_pipe._start
    monkeypatch.setattr(cdp_pipe, "_start", lambda args: made.append(start(args)) or made[0])
    before = time.monotonic()
    with pytest.raises(OSError, match="did not answer"):
        cdp_pipe.Browser([*program[:2], "--deaf", program[2]], wait=1)
    assert made[0][0].wait(10) is not None and time.monotonic() - before < 15 and not cdp_pipe._keys
