"""Files ALICE sent with send_file, on the phone (#1206): /api/file_get serves only files on the sent list, with the
key or a short-lived signed link from /api/file_link (the phone's browser or viewer can't send the key header); a
download is an attachment, an inline page is sandboxed."""

from __future__ import annotations

import time
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from alice.app import server
from alice.app.server import AppServer, AppState
from tests.conftest import FakeProvider, make_config

STATIC = Path(server.__file__).parent / "static"


@pytest.fixture
def app(workdir):
    cfg = make_config({"brain": ["a:m"], "fast": ["a:m"], "vision": ["a:m"]})
    prov = FakeProvider("a", lambda *a, **k: "ok")
    st = AppState(cfg, workdir, "auto", provider_factory=lambda pc: prov)
    srv = AppServer(st, owns_state=False).start()
    base = srv.url.split("/?")[0]
    keyed = httpx.Client(base_url=base, headers={"X-Alice-Token": st.token}, timeout=10)
    bare = httpx.Client(base_url=base, timeout=10)  # a browser or viewer the phone hands a link to
    yield st, keyed, bare
    keyed.close()
    bare.close()
    srv.stop()
    st.shutdown()


@pytest.fixture
def sent(monkeypatch, tmp_path):
    from alice.tools import meta

    page = tmp_path / "karşılaştırma.html"
    page.write_text("<html><body><script>fetch('/api/status')</script>hi</body></html>", encoding="utf-8")
    pic = tmp_path / "onizleme.png"
    pic.write_bytes(b"\x89PNG\r\n\x1a\nfake")
    other = tmp_path / "secret.txt"
    other.write_text("secret", encoding="utf-8")
    monkeypatch.setattr(meta, "SENT_FILES", {str(page), str(pic)})
    return page, pic, other


def _link(client: httpx.Client, path: Path) -> str:
    r = client.get("/api/file_link", params={"path": str(path)})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] and body["url"].startswith("/api/file_get?") and body["expires"] > time.time()
    return body["url"]


def test_file_get_needs_the_key_or_a_signed_link(app, sent):
    st, keyed, bare = app
    page, pic, _ = sent
    assert bare.get("/api/file_get", params={"path": str(pic)}).status_code == 403
    assert bare.get("/api/file_link", params={"path": str(pic)}).status_code == 403
    r = keyed.get("/api/file_get", params={"path": str(pic)})
    assert r.status_code == 200 and r.content.startswith(b"\x89PNG")
    r = bare.get(_link(keyed, pic))
    assert r.status_code == 200 and r.content.startswith(b"\x89PNG")


def test_a_download_is_an_attachment_with_the_files_name(app, sent):
    st, keyed, bare = app
    page, pic, _ = sent
    r = bare.get(_link(keyed, page))
    assert r.status_code == 200
    cd = r.headers["Content-Disposition"]
    assert cd.startswith("attachment;") and "filename*=UTF-8''kar%C5%9F%C4%B1la%C5%9Ft%C4%B1rma.html" in cd
    assert r.headers["Content-Type"].startswith("text/html")
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    assert r.headers["Cache-Control"] == "no-store"
    assert r.headers["Referrer-Policy"] == "no-referrer"
    assert "Content-Security-Policy" not in r.headers


def test_an_inline_page_is_sandboxed(app, sent):
    st, keyed, bare = app
    page, pic, _ = sent
    r = bare.get(_link(keyed, page) + "&inline=1")
    assert r.status_code == 200 and b"<script>" in r.content
    assert r.headers["Content-Disposition"].startswith("inline;")
    csp = r.headers["Content-Security-Policy"]
    assert csp.startswith("sandbox") and "allow-same-origin" not in csp


def test_a_link_is_only_for_its_own_file_and_runs_out(app, sent):
    st, keyed, bare = app
    page, pic, other = sent
    url = _link(keyed, pic)
    q = {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}
    # another path with the same signature: refused before it is even looked up
    assert bare.get("/api/file_get", params={**q, "path": str(page)}).status_code == 403
    assert bare.get("/api/file_get", params={**q, "path": str(other)}).status_code == 403
    # a changed expiry or signature
    assert bare.get("/api/file_get", params={**q, "e": str(int(q["e"]) + 60)}).status_code == 403
    assert bare.get("/api/file_get", params={**q, "k": "0" * 40}).status_code == 403
    assert bare.get("/api/file_get", params={**q, "e": "soon"}).status_code == 403
    # an expired one, even signed right
    old = int(time.time()) - 5
    expired = {"path": str(pic), "e": str(old), "k": server.file_sig(str(pic), old, st.token)}
    assert bare.get("/api/file_get", params=expired).status_code == 403
    # one signed far ahead (not made by file_link) is refused too
    far = int(time.time()) + 365 * 86400
    assert bare.get("/api/file_get", params={"path": str(pic), "e": str(far),
                                             "k": server.file_sig(str(pic), far, st.token)}).status_code == 403
    # signed with another key
    e = int(time.time()) + 60
    assert bare.get("/api/file_get", params={"path": str(pic), "e": str(e),
                                             "k": server.file_sig(str(pic), e, "not-the-key")}).status_code == 403


def test_only_files_alice_sent_are_served_or_linked(app, sent):
    st, keyed, bare = app
    page, pic, other = sent
    for bad in (str(other), str(pic.parent / "x" / ".." / pic.name), str(pic) + "/../secret.txt", ""):
        assert keyed.get("/api/file_get", params={"path": bad}).status_code == 404, bad
        assert keyed.get("/api/file_link", params={"path": bad}).status_code == 404, bad
    # a signed link for a file that is not on the list (signed with the right key) still gets nothing
    e = int(time.time()) + 60
    r = bare.get("/api/file_get", params={"path": str(other), "e": str(e), "k": server.file_sig(str(other), e, st.token)})
    assert r.status_code == 404 and b"secret" not in r.content


def test_a_sent_file_that_was_deleted_is_a_clear_404(app, sent):
    st, keyed, bare = app
    page, pic, _ = sent
    url = _link(keyed, pic)
    pic.unlink()
    r = bare.get(url)
    assert r.status_code == 404 and r.json()["ok"] is False


def test_a_new_key_ends_old_links(app, sent):
    st, keyed, bare = app
    page, pic, _ = sent
    url = _link(keyed, pic)
    st.token = "a-brand-new-key"
    assert bare.get(url).status_code == 403


def test_file_link_helpers():
    exp_now = 1_000_000.0
    link = server.file_link("C:\\a b\\r.pdf", "key", now=exp_now)
    q = {k: v[0] for k, v in parse_qs(urlparse(link["url"]).query).items()}
    assert q["path"] == "C:\\a b\\r.pdf" and int(q["e"]) == int(exp_now) + server.FILE_LINK_TTL
    assert server.file_link_ok(q["path"], q["e"], q["k"], "key", now=exp_now)
    assert not server.file_link_ok(q["path"], q["e"], q["k"], "key", now=exp_now + server.FILE_LINK_TTL + 1)
    assert not server.file_link_ok(q["path"] + "x", q["e"], q["k"], "key", now=exp_now)
    mime, h = server.file_get_headers(Path("a.HTM"), inline=False)
    assert mime == "text/html; charset=utf-8" and h["Content-Disposition"].startswith("attachment;")
    mime, h = server.file_get_headers(Path('we"ird\r\nname.png'), inline=True)
    assert mime == "image/png" and "\r" not in h["Content-Disposition"] and "\n" not in h["Content-Disposition"]
    assert 'filename="we_ird_name.png"' in h["Content-Disposition"]


def test_past_cards_render_on_the_phone_after_a_restart(tmp_path):
    """display_history puts the files of past send_file calls back on the list, so the phone's history cards can be
    opened and saved after ALICE restarts (the list lives in memory)."""
    from alice.tools import meta

    f = tmp_path / "rapor.pdf"
    f.write_bytes(b"%PDF")
    msgs = [{"role": "system", "content": "s"}, {"role": "user", "content": "gönder"},
            {"role": "assistant", "content": "", "tool_calls": [
                {"id": "c1", "function": {"name": "send_file", "arguments": "{}"}}]},
            {"role": "tool", "tool_call_id": "c1", "content": "Shown to the user: rapor.pdf",
             "_files": [{"path": str(f), "name": "rapor.pdf", "size": 4}]}]
    meta.SENT_FILES.discard(str(f))
    items = server.display_history(msgs, {})
    tool = next(it for it in items if it["type"] == "tool")
    assert tool["files"] == [{"path": str(f), "name": "rapor.pdf", "size": 4}]
    assert str(f) in meta.SENT_FILES
    meta.SENT_FILES.discard(str(f))


def test_the_phone_page_opens_and_saves_files_without_a_silent_path():
    js = (STATIC / "dm.js").read_text(encoding="utf-8")
    # the Android app's own save/open (its WebView has no downloads, new windows or share sheet)
    assert "NATIVE.saveFile(" in js and "NATIVE.openFile(" in js
    # a browser: the share sheet with the file, else a real download from a signed link
    assert "navigator.share({ files: [file]" in js and "/api/file_link?path=" in js
    # every way ends in a toast
    assert '_("Saved to Downloads")' in js and "dmFileFailed(f, e)" in js
    # the Open and Download buttons are separate, and a picture opens in the app's viewer, not a new window
    cards = js[js.index("function dmFileCards(files)"):]
    assert 'el("button", "lu-file-open")' in cards and "dmFileSave(f)" in cards and "window.open(img.src" not in js
    java = (Path(server.__file__).parents[2] / "android/app/src/main/java/com/hayatexe/alice/MainActivity.java")
    if java.exists():
        src = java.read_text(encoding="utf-8")
        assert "public String saveFile(" in src and "public String openFile(" in src


def test_a_page_shown_inside_the_app_runs_no_scripts():
    # Android gives window.AliceNative to every frame, and the app can't see which one calls.
    js = (STATIC / "dm.js").read_text(encoding="utf-8")
    assert 'fr.setAttribute("sandbox", NATIVE ? "" : "allow-scripts ' in js
    prism = (STATIC / "prism.js").read_text(encoding="utf-8")
    assert prism.count('el("iframe")') == 1 and 'f.setAttribute("sandbox", "");' in prism
