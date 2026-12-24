"""What the account server shows a browser (alice/account/pages.py), over real HTTP."""

from __future__ import annotations

import json
import re
from http.client import HTTPConnection
from threading import Thread

import pytest

from alice.account import api, link, pages, settings
from alice.app.server import STATIC
from tests.test_account_client import fast_argon  # noqa: F401 (autouse fixture)
from tests.test_account_link import HOST, Server


@pytest.fixture
def web(tmp_path):
    server = Server(tmp_path)
    httpd = api.make_server(server.api, "127.0.0.1", 0)
    Thread(target=httpd.serve_forever, daemon=True).start()

    def get(path, host=HOST, method="GET", **headers):
        conn = HTTPConnection("127.0.0.1", httpd.server_address[1], timeout=10)
        try:
            conn.request(method, path, headers={"Host": host, **{k.replace("_", "-"): v for k, v in headers.items()}})
            r = conn.getresponse()
            return r.status, {k.lower(): v for k, v in r.getheaders()}, r.read()
        finally:
            conn.close()

    get.server = server
    yield get
    httpd.shutdown()
    httpd.server_close()
    server.store.close()


def test_the_page_and_everything_it_loads_come_from_here_under_a_strict_policy(web):
    status, head, body = web("/account/signin")
    assert status == 200 and head["content-type"] == "text/html; charset=utf-8"
    csp = head["content-security-policy"]
    rules = dict(r.strip().split(" ", 1) for r in csp.split(";"))
    assert rules["default-src"] == rules["frame-ancestors"] == rules["form-action"] == rules["base-uri"] == "'none'"
    assert {k: v for k, v in rules.items() if v != "'none'"} == {  # nothing inline, and of this address its own part alone
        **dict.fromkeys(("script-src", "style-src", "font-src"), f"https://{HOST}/account/page/"),
        "connect-src": f"https://{HOST}/account/v1/", "img-src": f"https://{HOST}/account/"}
    assert head["cross-origin-opener-policy"] == "same-origin-allow-popups"  # not the one of ALICE's pages: never held by them
    assert head["cache-control"] == "no-store" and head["referrer-policy"] == "no-referrer"
    assert head["x-content-type-options"] == "nosniff" and "max-age=" in head["strict-transport-security"]
    text = body.decode()
    assert not re.search(r"<script(?![^>]*\s(?:src=|type=\"application/json\"))|\son\w+=|style=", text, re.I)
    loaded = re.findall(r'(?:src|href)="(/account/[^"]+)"', text)
    css = web("/account/page/account-page.css")[2].decode() + web("/account/page/atelier.css")[2].decode()
    assert len(loaded) >= 5
    for path in set(loaded) - {"/account/privacy"}:  # there when the owner wrote one
        status, head, data = web(path)
        assert status == 200 and data, path
    fonts = [f for f in pages._ACCOUNT if f.endswith(".woff2")]
    for path in fonts:
        assert path.rsplit("/", 1)[1] in css
        status, head, _ = web(path)
        assert status == 200 and head["content-type"] == "font/woff2" and "max-age" in head["cache-control"]
    # the page's own style sheets ask for nothing the server doesn't give
    for wanted in re.findall(r"url\([\"']?([^)\"']+)", web("/account/page/account-page.css")[2].decode()):
        assert wanted.startswith("data:") or web(wanted if wanted.startswith("/") else "/account/page/" + wanted)[0] == 200, wanted


def test_the_first_address_goes_to_the_page_and_nothing_else_is_there(web):
    for path in ("/", "/account", "/account/", "/account/account", "/account/account/signin"):
        assert web(path)[0] == 302 and web(path)[1]["location"] == link.PAGE, path
    for path in ("/account/../config.toml", "/account/page/settings.js", "/account/page/account.html", "/account/page/", "/static/app.js",
                 "/lumiere", "/account/nothing", "/etc/passwd", "/account/%2e%2e/api.py"):
        assert web(path)[0] == 404, path
    assert web("/account/signin", host="evil.example")[0] == 404  # another name that points here
    assert web("/account/signin", host=HOST + ":443")[0] == 200
    assert web("/account/signin", method="POST")[0] == 404


def test_the_text_about_what_is_kept_is_there_only_when_the_owner_wrote_one(web):
    server = web.server
    assert web("/account/privacy")[0] == 404
    server.api.settings = settings.Settings(notice="We keep <b>little</b>.\n\nAsk ada@example.com & go.")
    assert web("/privacy")[1]["location"] == "/account/privacy"  # where it was
    status, head, body = web("/account/privacy")
    assert status == 200 and "'none'" in head["content-security-policy"]
    text = body.decode()
    assert "<p>We keep &lt;b&gt;little&lt;/b&gt;.</p><p>Ask ada@example.com &amp; go.</p>" in text
    assert "<script" not in text


def test_the_page_speaks_turkish_with_the_servers_own_words_too(web, monkeypatch):
    words = {"Continue": "Devam", "That code isn't right.": "Kod doğru değil.", "Only in Settings": "Ayarlar",
             "This page was opened in another browser first. Go back to ALICE and start again.": "Başka </script> tarayıcı"}
    monkeypatch.setattr(pages, "catalog", lambda lang: words)
    pages._strings.cache_clear()
    try:
        body = web("/account/signin", Accept_Language="tr-TR,tr;q=0.9,en;q=0.8")[2].decode()
    finally:
        pages._strings.cache_clear()
    block = re.search(r'id="alice-i18n">(.*?)</script>', body, re.S).group(1)
    data = json.loads(block)
    assert '<html lang="tr">' in body and data["lang"] == "tr"
    assert data["catalog"] == {k: v for k, v in words.items() if k != "Only in Settings"}
    assert '<html lang="en">' in web("/account/signin", Accept_Language="de")[2].decode()


def test_a_test_server_without_a_name_shows_the_page_on_its_loopback_address(tmp_path):
    server = Server(tmp_path)
    server.api.passkeys, server.api.links = None, link.Links(server.api, server.settings)
    httpd = api.make_server(server.api, "127.0.0.1", 0)
    Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        conn = HTTPConnection("127.0.0.1", httpd.server_address[1], timeout=10)
        conn.request("GET", "/account/signin")
        r = conn.getresponse()
        assert r.status == 200 and b"account-page.js" in r.read()
        conn.close()
    finally:
        httpd.shutdown()
        httpd.server_close()
        server.store.close()


def test_every_file_of_the_page_exists():
    for name in {*pages._ACCOUNT.values(), *pages._PASSKEYS.values()}:
        assert (STATIC / name).is_file(), name
        assert (STATIC / name).suffix in pages._TYPES
