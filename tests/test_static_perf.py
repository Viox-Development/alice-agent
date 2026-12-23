"""Static files: gzipped for clients that take it, revalidated with an ETag (304 when unchanged), and never served
stale after the file changes on disk."""

from __future__ import annotations

import gzip
import os

import httpx
import pytest

from alice.app import server, statics
from alice.app.server import AppServer, AppState, _accepts_gzip
from tests.conftest import FakeProvider, make_config


@pytest.fixture
def served(workdir):
    cfg = make_config({"brain": ["a:m"], "fast": ["a:m"], "vision": ["a:m"]})
    prov = FakeProvider("a", lambda *a, **k: "ok")
    st = AppState(cfg, workdir, "auto", provider_factory=lambda pc: prov)
    srv = AppServer(st, owns_state=False).start()
    yield srv.url.split("/?")[0], st.token
    srv.stop()
    st.shutdown()


@pytest.fixture
def base(served):
    return served[0]


def _raw_get(base: str, path: str, **headers: str) -> tuple[httpx.Response, bytes]:
    """Response and its body exactly as sent: httpx would add Accept-Encoding and undo gzip by itself."""
    with httpx.Client(base_url=base, timeout=10) as c:
        req = c.build_request("GET", path)
        req.headers.pop("Accept-Encoding", None)
        req.headers.update(headers)
        r = c.send(req, stream=True)
        try:
            return r, b"".join(r.iter_raw())
        finally:
            r.close()


def test_script_is_gzipped_when_the_client_accepts_it(base):
    r, body = _raw_get(base, "/static/ui.js", **{"Accept-Encoding": "gzip, deflate"})
    assert r.status_code == 200 and r.headers["Content-Encoding"] == "gzip"
    assert r.headers["Cache-Control"] == "no-cache" and r.headers["ETag"]
    assert gzip.decompress(body) == (server.STATIC / "ui.js").read_bytes()
    assert int(r.headers["Content-Length"]) == len(body) < len(gzip.decompress(body)) // 2


def test_plain_body_without_accept_encoding_or_with_q0(base):
    raw = (server.STATIC / "app.css").read_bytes()
    for headers in ({}, {"Accept-Encoding": "gzip;q=0, br"}):
        r, body = _raw_get(base, "/static/app.css", **headers)
        assert body == raw and "Content-Encoding" not in r.headers


def test_unchanged_file_answers_304_with_no_body(base):
    first, _body = _raw_get(base, "/static/m.js")
    tag = first.headers["ETag"]
    again, body = _raw_get(base, "/static/m.js", **{"If-None-Match": f'"other", {tag}'})
    assert again.status_code == 304 and body == b"" and again.headers["ETag"] == tag


def test_binary_files_are_not_gzipped(base):
    r, body = _raw_get(base, "/static/Geist.woff2", **{"Accept-Encoding": "gzip"})
    assert body == (server.STATIC / "Geist.woff2").read_bytes() and "Content-Encoding" not in r.headers


def test_a_changed_file_gets_a_new_etag_and_new_bytes(base, tmp_path, monkeypatch):
    static = tmp_path / "static"
    static.mkdir()
    f = static / "app.js"
    f.write_text("let a = 1;\n" * 400, encoding="utf-8")
    monkeypatch.setattr(statics, "STATIC", static)
    monkeypatch.setattr(statics, "_STATIC_CACHE", {})
    old, body = _raw_get(base, "/static/app.js")
    assert body == f.read_bytes()
    f.write_text("let b = 2;\n" * 400, encoding="utf-8")
    st = f.stat()
    os.utime(f, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))  # coarse mtime clocks (Windows, some FS)
    new, body = _raw_get(base, "/static/app.js", **{"If-None-Match": old.headers["ETag"]})
    assert new.status_code == 200 and body == f.read_bytes() and new.headers["ETag"] != old.headers["ETag"]


def test_unknown_static_name_is_still_404(base):
    assert _raw_get(base, "/static/server.py")[0].status_code == 404


@pytest.mark.parametrize(("header", "ok"), [
    (None, False), ("", False), ("gzip", True), ("deflate, GZIP", True), ("br;q=1, gzip;q=0.5", True),
    ("gzip;q=0", False), ("gzip; q=0.0", False), ("*", True), ("identity", False), ("gzip;q=x", False),
])
def test_accepts_gzip(header, ok):
    assert _accepts_gzip(header) is ok


@pytest.mark.parametrize("page", ["/", "/m", "/quick"])
def test_app_pages_are_gzipped_for_lan_clients_and_never_cached(served, page, monkeypatch):
    base, token = served
    # the test talks over 127.0.0.1; make the handler see a phone on the LAN
    real = server.BaseHTTPRequestHandler.__init__

    def as_lan(self, request, client_address, srv):
        real(self, request, ("192.168.1.20", client_address[1]), srv)

    monkeypatch.setattr(server.BaseHTTPRequestHandler, "__init__", as_lan)
    r, body = _raw_get(base, f"{page}?t={token}", **{"Accept-Encoding": "gzip"})
    assert r.status_code == 200 and r.headers["Content-Encoding"] == "gzip"
    assert r.headers["Cache-Control"] == "no-store" and "Content-Security-Policy" in r.headers
    html = gzip.decompress(body).decode("utf-8")
    assert token in html and "{{TOKEN}}" not in html
    plain, body = _raw_get(base, f"{page}?t={token}")
    assert "Content-Encoding" not in plain.headers and body.decode("utf-8") == html


def test_app_page_on_this_computer_is_sent_plain(served):
    base, token = served
    r, body = _raw_get(base, f"/m?t={token}", **{"Accept-Encoding": "gzip"})
    assert r.status_code == 200 and "Content-Encoding" not in r.headers and token in body.decode("utf-8")


def test_static_entry_refuses_a_name_outside_the_list():
    with pytest.raises(KeyError):
        server._static_entry("../server.py", "text/plain")
