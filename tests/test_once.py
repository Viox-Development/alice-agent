"""The addresses that ALICE puts on a browser's command line (alice/app/once.py): with a one-time code, not the key."""

from __future__ import annotations

import http.client
import threading
from http.server import BaseHTTPRequestHandler
from types import SimpleNamespace

import pytest

from alice.app import live, once, quick, window
from alice.app.server import QuietHTTPServer, make_handler

KEY = "made-up-key-0123456789"


def her_handler():
    return make_handler(SimpleNamespace(token=KEY, allowed_hosts={"127.0.0.1"}, preview_token="x"))


@pytest.fixture
def serve():
    running = []

    def start(handler):
        httpd = QuietHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        running.append(httpd)
        return httpd.server_address[1]

    yield start
    for httpd in running:
        httpd.shutdown()
        httpd.server_close()


@pytest.fixture
def port(serve):
    return serve(her_handler())


def ask(port, path, method="GET", key=""):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        c.request(method, path, body=b"{}" if method == "POST" else None, headers={"X-Alice-Token": key} if key else {})
        r = c.getresponse()
        r.read()
        return r.status, r.getheader("Location")
    finally:
        c.close()


@pytest.mark.parametrize("page", once.PAGES)
def test_the_code_opens_the_page_once(port, page):
    start = f"http://127.0.0.1:{port}"
    url = once.address(f"{start}{page}?t={KEY}&talk=1")
    assert url.startswith(f"{start}{page}?c=") and url.endswith("&talk=1") and KEY not in url
    assert ask(port, url[len(start):]) == (303, f"{page}?t={KEY}&talk=1")
    assert ask(port, f"{page}?t={KEY}")[0] == 200
    assert ask(port, url[len(start):]) == (403, None)


def test_a_code_is_only_for_who_has_the_key(port):
    assert ask(port, "/api/once", "POST")[0] == 403 and ask(port, "/api/once", "POST", "wrong")[0] == 403
    assert ask(port, "/?c=guess")[0] == 403
    code = once.address(f"http://127.0.0.1:{port}/?t={KEY}").split("c=")[1]
    assert ask(port, f"/api/state?c={code}")[0] == 403  # opens a page, and is no key for the API


def test_the_phones_server_gives_and_takes_no_codes(serve):
    class Phone(her_handler()):
        phone = True

    port = serve(Phone)
    assert ask(port, "/api/once", "POST", KEY)[0] == 403 and ask(port, "/?c=x")[0] == 403


def test_a_code_runs_out():
    now = [0.0]
    codes = once.Codes(lambda: now[0])
    late, used = codes.new(), codes.new()
    assert codes.take(used) and not codes.take(used)
    now[0] = once.LIFE
    assert not codes.take(late)


def test_a_core_from_before_the_codes_still_gets_its_window(serve):
    class Old(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_error(404)

        def log_message(self, *a):
            pass

    url = f"http://127.0.0.1:{serve(Old)}/quick?t={KEY}"
    assert once.address(url) == url


def test_without_an_answer_the_key_is_left_out(monkeypatch):
    def refuse(self, *a, **k):
        raise ConnectionRefusedError

    monkeypatch.setattr(once.urllib.request.OpenerDirector, "open", refuse)
    assert once.address(f"http://127.0.0.1:1/quick?t={KEY}") == "http://127.0.0.1:1/quick"
    assert once.address("https://example.com/?t=x") == "https://example.com/?t=x"  # not ours: nothing is asked


def test_no_browser_gets_the_key_on_its_command_line(monkeypatch, port):
    said = []
    monkeypatch.setattr(window, "_browser_candidates", lambda: ["browser"])
    monkeypatch.setattr("subprocess.Popen", lambda cmd, **kw: said.append(cmd) or SimpleNamespace(wait=lambda: 0))
    monkeypatch.setattr(quick, "screen_size", lambda: (1920, 1080))
    base = f"http://127.0.0.1:{port}"
    quick.QuickBar._launch(f"{base}/quick?t={KEY}")
    live._browser_window(f"{base}/live?t={KEY}")
    window.open_window(f"{base}/?t={KEY}", prefer="app", quiet=False)
    assert len(said) == 3
    for cmd in said:
        assert any(part.startswith("--app=") and "?c=" in part for part in cmd) and KEY not in " ".join(cmd)
