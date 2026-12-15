"""The translation catalog is served once as /static/i18n/<lang>.js and kept by the browser (#1045), instead of being
written into every page, which is no-store and was mostly catalog in Turkish (583 KB of the 281 KB index.html)."""

from __future__ import annotations

import gzip
import json
import re

import httpx
import pytest

from alice import i18n
from alice.app import server
from alice.app.server import AppServer, AppState
from tests.conftest import FakeProvider, make_config

PAGES = ("index.html", "m.html", "quick.html")


@pytest.fixture
def served(workdir):
    cfg = make_config({"brain": ["a:m"], "fast": ["a:m"], "vision": ["a:m"]})
    prov = FakeProvider("a", lambda *a, **k: "ok")
    st = AppState(cfg, workdir, "auto", provider_factory=lambda pc: prov)
    srv = AppServer(st, owns_state=False).start()
    yield srv.url.split("/?")[0], st.token
    srv.stop()
    st.shutdown()


def _get(base: str, path: str, **headers: str) -> tuple[httpx.Response, bytes]:
    with httpx.Client(base_url=base, timeout=10) as c:
        req = c.build_request("GET", path)
        req.headers.pop("Accept-Encoding", None)
        req.headers.update(headers)
        r = c.send(req, stream=True)
        try:
            return r, b"".join(r.iter_raw())
        finally:
            r.close()


def _catalog_src(page: str) -> str:
    return re.search(r'<script src="(/static/i18n/tr\.js\?v=[0-9a-f]+)"></script>', page).group(1)


@pytest.mark.parametrize("name", PAGES)
def test_every_page_template_has_the_spot_the_script_goes_into(name):
    # _page() closes the JSON block and opens the catalog's script tag at "{{I18N}}</script>"
    assert (server.STATIC / name).read_text(encoding="utf-8").count("{{I18N}}</script>") == 1


@pytest.mark.parametrize("path", ["/", "/m", "/quick"])
def test_turkish_pages_no_longer_carry_the_catalog(served, path):
    base, token = served
    english = httpx.get(f"{base}{path}?t={token}").text
    i18n.set_language("tr")
    turkish = httpx.get(f"{base}{path}?t={token}").text
    catalog = json.dumps(i18n.catalog("tr"), ensure_ascii=False)
    assert len(catalog) > 100_000  # the real catalog, so the size check below means something
    assert len(turkish.encode()) - len(english.encode()) < 2_000
    assert "/static/i18n/" not in english
    # the catalog script comes before i18n.js, which reads it
    assert turkish.index(_catalog_src(turkish)) < turkish.index('src="/static/i18n.js"')


def test_catalog_script_is_kept_by_its_version_and_revalidated_without_it(served):
    base, token = served
    i18n.set_language("tr")
    src = _catalog_src(httpx.get(f"{base}/m?t={token}").text)
    r, body = _get(base, src, **{"Accept-Encoding": "gzip"})
    assert r.status_code == 200 and r.headers["Content-Encoding"] == "gzip"
    assert r.headers["Cache-Control"] == "max-age=31536000, immutable"
    assert r.headers["Content-Type"].startswith("text/javascript")
    text = gzip.decompress(body).decode()
    assert text.startswith("window.ALICE_CATALOG = ") and text.endswith(";\n")
    assert json.loads(text[len("window.ALICE_CATALOG = "):-2]) == i18n.catalog("tr")
    etag = r.headers["ETag"]
    assert src.endswith("v=" + etag.strip('"'))  # the page names exactly this catalog
    # without the version (or with an old one) the browser must ask each time: an update changes the catalog
    for path in ("/static/i18n/tr.js", "/static/i18n/tr.js?v=old"):
        r, _body = _get(base, path)
        assert r.status_code == 200 and r.headers["Cache-Control"] == "no-cache"
    r, body = _get(base, "/static/i18n/tr.js", **{"If-None-Match": etag})
    assert r.status_code == 304 and body == b"" and r.headers["ETag"] == etag


def test_catalog_needs_no_token_and_only_serves_known_languages(served):
    base, _token = served
    assert httpx.get(f"{base}/static/i18n/tr.js").status_code == 200  # loaded by the page before any API call
    for path in ("/static/i18n/en.js", "/static/i18n/xx.js", "/static/i18n/tr.json", "/static/i18n/../server.py",
                 "/static/i18n/tr"):
        assert httpx.get(f"{base}{path}").status_code == 404, path


def test_changed_catalog_gets_a_new_version(monkeypatch):
    monkeypatch.setattr(i18n, "catalog", lambda lang, _c={"A": "a"}: _c)
    first = server._catalog_script("tr")
    assert server._catalog_script("tr") is not None and server._catalog_script("tr")[0] == first[0]
    monkeypatch.setattr(i18n, "catalog", lambda lang, _c={"A": "b"}: _c)
    assert server._catalog_script("tr")[0] != first[0]
