"""Tests for the direct downloader (alice/tools/fetch_file.py).

Every test stays offline: most use a fake opener, and the few that speak real HTTP use a server on 127.0.0.1.
"""

from __future__ import annotations

import ctypes
import http.server
import io
import threading
import urllib.error
from email.message import Message
from pathlib import Path

import pytest

from alice.tools import fetch_file as ff
from alice.tools.base import ToolError


@pytest.fixture(autouse=True)
def _fresh_jobs(monkeypatch):
    monkeypatch.setattr(ff, "_JOBS", [])


class FakeResp:
    """Just enough of an HTTP response for fetch()."""

    def __init__(self, body=b"", headers=None, url=None, fail_after=None, gate=None):
        self.headers = Message()
        for k, v in (headers or {"Content-Type": "application/octet-stream"}).items():
            self.headers[k] = v
        self._buf = io.BytesIO(body)
        self._url = url
        self._fail_after = fail_after
        self._gate = gate
        self.closed = False
        self.reads = 0

    def geturl(self):
        return self._url

    def read(self, n=-1):
        if self._gate is not None:
            self._gate.wait(5)
        self.reads += 1
        if self._fail_after is not None and self.reads > self._fail_after:
            raise ConnectionResetError("connection reset by peer")
        return self._buf.read(min(n, 4))

    def close(self):
        self.closed = True

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def opener_for(resp, seen=None):
    def open_(req, timeout=None):
        if seen is not None:
            seen.append((req, timeout))
        if isinstance(resp, BaseException):
            raise resp
        if resp._url is None:  # no redirect: the final address is the asked one
            resp._url = req.full_url
        return resp

    return open_


# downloads_dir -----------------------------------------------------------------------------------------------


def test_downloads_dir_falls_back_to_home_downloads(monkeypatch, tmp_path):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.delattr(ctypes, "windll", raising=False)
    assert ff.downloads_dir() == tmp_path / "Downloads"


def test_downloads_dir_uses_the_known_folder_on_windows(monkeypatch, tmp_path):
    moved = tmp_path / "D" / "Indirmeler"
    freed = []

    class Shell32:
        def SHGetKnownFolderPath(self, guid_ref, flags, token, path_ref):  # noqa: N802 - Windows API name
            path_ref._obj.value = str(moved)
            return 0

    class Ole32:
        def CoTaskMemFree(self, p):  # noqa: N802 - Windows API name
            freed.append(p)

    class WinDll:
        shell32 = Shell32()
        ole32 = Ole32()

    monkeypatch.setattr(ctypes, "windll", WinDll(), raising=False)
    assert ff.downloads_dir() == moved
    assert len(freed) == 1


def test_downloads_dir_falls_back_when_the_known_folder_call_fails(monkeypatch, tmp_path):
    class Shell32:
        def SHGetKnownFolderPath(self, *a):  # noqa: N802 - Windows API name
            return -2147024894  # E_FILENOTFOUND

    class WinDll:
        shell32 = Shell32()

    monkeypatch.setattr(ctypes, "windll", WinDll(), raising=False)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    assert ff.downloads_dir() == tmp_path / "Downloads"


# file names --------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("url", "cd", "want"),
    [
        ("https://x.test/dl?id=1", 'attachment; filename="Setup 1.2.exe"', "Setup 1.2.exe"),
        ("https://x.test/dl", "attachment; filename*=UTF-8''%C3%96rnek%20Dosya.zip", "Örnek Dosya.zip"),
        ("https://x.test/files/My%20Tool.msi", "", "My Tool.msi"),
        ("https://x.test/files/My%20Tool.msi", "inline", "My Tool.msi"),
        ("https://x.test/", "", "indirilen"),
    ],
)
def test_filename_prefers_content_disposition_then_the_path(url, cd, want):
    headers = Message()
    if cd:
        headers["Content-Disposition"] = cd
    assert ff._filename(url, headers) == want


@pytest.mark.parametrize(
    ("name", "want"),
    [
        ("plain.exe", "plain.exe"),
        ('a<b>c:d"e/f\\g|h?i*j.txt', "a_b_c_d_e_f_g_h_i_j.txt"),
        ("tab\there\x00.bin", "tab_here_.bin"),
        ("  .hidden. ", "hidden"),
        ("../../etc/passwd", "_.._etc_passwd"),
        ("...", "indirilen"),
        ("", "indirilen"),
    ],
)
def test_safe_removes_characters_folders_cannot_hold(name, want):
    assert ff._safe(name) == want


def test_safe_caps_the_length():
    assert ff._safe("a" * 300 + ".exe") == "a" * 180


def test_unique_numbers_names_already_taken_or_downloading(tmp_path):
    assert ff._unique(tmp_path, "a.zip") == tmp_path / "a.zip"
    (tmp_path / "a.zip").write_bytes(b"1")
    (tmp_path / "a (1).zip.part").write_bytes(b"2")
    assert ff._unique(tmp_path, "a.zip") == tmp_path / "a (2).zip"


# fetch -------------------------------------------------------------------------------------------------------


def test_fetch_saves_the_file_and_records_the_job(tmp_path):
    seen = []
    body = b"MZ" + b"\x00" * 30
    resp = FakeResp(body, {"Content-Type": "application/x-msdownload", "Content-Length": str(len(body))},
                    url="https://cdn.test/Tool-Setup.exe")
    d = ff.fetch("https://example.test/get", folder=tmp_path / "dl", opener=opener_for(resp, seen))
    out = tmp_path / "dl" / "Tool-Setup.exe"
    assert d["state"] == "complete" and d["file"] == str(out)
    assert d["bytes"] == d["total"] == len(body) and d["error"] == ""
    assert d["url"] == "https://example.test/get"
    assert out.read_bytes() == body and not list(out.parent.glob("*.part"))
    assert resp.closed
    req, timeout = seen[0]
    assert timeout == 30 and req.get_header("User-agent") == ff.UA and req.get_header("Accept") == "*/*"
    assert ff.jobs()[0]["file"] == str(out)


def test_fetch_uses_the_given_url_when_the_response_has_no_geturl(tmp_path):
    class NoUrl(FakeResp):
        @property
        def geturl(self):
            raise AttributeError("geturl")

    resp = NoUrl(b"abc")
    d = ff.fetch("https://example.test/data/report.csv", folder=tmp_path, opener=opener_for(resp))
    assert Path(d["file"]).name == "report.csv"


def test_fetch_without_content_length_reports_zero_total(tmp_path):
    d = ff.fetch("https://example.test/a.bin", folder=tmp_path, opener=opener_for(FakeResp(b"12345")))
    assert d["state"] == "complete" and d["total"] == 0 and d["bytes"] == 5


def test_fetch_does_not_overwrite_an_earlier_download(tmp_path):
    (tmp_path / "file.bin").write_bytes(b"old")
    d = ff.fetch("https://example.test/file.bin", folder=tmp_path, opener=opener_for(FakeResp(b"new")))
    assert Path(d["file"]).name == "file (1).bin"
    assert (tmp_path / "file.bin").read_bytes() == b"old"


@pytest.mark.parametrize("code", [401, 403, 407])
def test_fetch_sends_sign_in_answers_to_the_browser(tmp_path, code):
    err = urllib.error.HTTPError("https://example.test/x", code, "no", Message(), None)
    with pytest.raises(ff.NeedsBrowser, match=f"sign-in \\({code}\\)"):
        ff.fetch("https://example.test/x", folder=tmp_path, opener=opener_for(err))
    assert ff.jobs() == []


def test_fetch_raises_other_http_errors(tmp_path):
    err = urllib.error.HTTPError("https://example.test/x", 404, "Not Found", Message(), None)
    with pytest.raises(urllib.error.HTTPError):
        ff.fetch("https://example.test/x", folder=tmp_path, opener=opener_for(err))


def test_fetch_refuses_a_page_and_closes_it(tmp_path):
    resp = FakeResp(b"<html>", {"Content-Type": "Text/HTML; charset=utf-8"})
    with pytest.raises(ff.NeedsBrowser, match="opens a page"):
        ff.fetch("https://example.test/login", folder=tmp_path, opener=opener_for(resp))
    assert resp.closed and list(tmp_path.iterdir()) == []


def test_fetch_marks_a_broken_transfer_interrupted_and_drops_the_part(tmp_path):
    resp = FakeResp(b"0123456789abcdef", fail_after=2)
    d = ff.fetch("https://example.test/big.iso", folder=tmp_path, opener=opener_for(resp))
    assert d["state"] == "interrupted" and "connection reset" in d["error"]
    assert d["bytes"] == 8
    assert list(tmp_path.iterdir()) == []


def test_fetch_returns_in_progress_and_keeps_going_in_the_background(tmp_path):
    gate = threading.Event()
    resp = FakeResp(b"slow body", gate=gate)
    d = ff.fetch("https://example.test/slow.bin", folder=tmp_path, wait=0.05, opener=opener_for(resp))
    assert d["state"] == "in_progress"
    assert (tmp_path / "slow.bin").exists() is False
    gate.set()
    for _ in range(200):
        if ff.jobs()[0]["state"] == "complete":
            break
        threading.Event().wait(0.02)
    assert ff.jobs()[0]["state"] == "complete"
    assert (tmp_path / "slow.bin").read_bytes() == b"slow body"


def test_fetch_uses_downloads_dir_when_no_folder_is_given(tmp_path, monkeypatch):
    monkeypatch.setattr(ff, "downloads_dir", lambda: tmp_path / "Downloads")
    d = ff.fetch("https://example.test/a.txt", opener=opener_for(FakeResp(b"hi")))
    assert d["file"] == str(tmp_path / "Downloads" / "a.txt")


def test_jobs_lists_newest_first_and_keeps_ten(tmp_path):
    for i in range(12):
        ff.fetch(f"https://example.test/f{i}.bin", folder=tmp_path, opener=opener_for(FakeResp(b"x")))
    names = [Path(j["file"]).name for j in ff.jobs()]
    assert names == [f"f{i}.bin" for i in range(11, 1, -1)]
    ff.jobs()[0]["state"] = "changed"  # a copy
    assert ff.jobs()[0]["state"] == "complete"


# real HTTP on 127.0.0.1 --------------------------------------------------------------------------------------


@pytest.fixture
def server():
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):  # noqa: N802 - http.server name
            if self.path == "/go":
                self.send_response(302)
                self.send_header("Location", "/real/App-2.0.zip")
                self.end_headers()
            elif self.path == "/real/App-2.0.zip":
                body = b"PK" + b"z" * 1000
                self.send_response(200)
                self.send_header("Content-Type", "application/zip")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            elif self.path == "/private.zip":
                self.send_response(403)
                self.end_headers()
            else:
                self.send_response(404)
                self.end_headers()

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()
    srv.server_close()


def test_fetch_follows_a_redirect_and_names_the_file_from_the_final_url(server, tmp_path):
    d = ff.fetch(f"{server}/go", folder=tmp_path)
    assert d["state"] == "complete" and Path(d["file"]).name == "App-2.0.zip"
    assert (tmp_path / "App-2.0.zip").read_bytes()[:2] == b"PK" and d["bytes"] == 1002


def test_fetch_over_http_sends_forbidden_links_to_the_browser(server, tmp_path):
    with pytest.raises(ff.NeedsBrowser):
        ff.fetch(f"{server}/private.zip", folder=tmp_path)


# download ----------------------------------------------------------------------------------------------------


def test_download_adds_https_to_a_bare_address(monkeypatch):
    seen = []
    monkeypatch.setattr(ff, "fetch", lambda url, wait: seen.append((url, wait)) or {"state": "complete"})
    assert ff.download("example.test/a.zip", wait=3) == {"state": "complete"}
    assert ff.download("http://example.test/b.zip") == {"state": "complete"}
    assert seen == [("https://example.test/a.zip", 3), ("http://example.test/b.zip", 240.0)]


def test_download_falls_back_to_the_extension_with_the_browsers_cookies(monkeypatch):
    from alice.tools import browser_ext

    def need(url, wait):
        raise ff.NeedsBrowser("the server asks for sign-in (403)")

    calls = []

    class Session:
        def __init__(self, hub):
            calls.append(("hub", hub))

        def download(self, url, wait):
            calls.append(("download", url, wait))
            return {"file": "", "url": url, "state": "in_progress"}

    monkeypatch.setattr(ff, "fetch", need)
    monkeypatch.setattr(browser_ext, "hub", lambda: "HUB")
    monkeypatch.setattr(browser_ext, "ExtBrowserSession", Session)
    d = ff.download("https://example.test/p.zip", wait=7)
    assert d["via"] == "browser" and d["state"] == "in_progress"
    assert calls == [("hub", "HUB"), ("download", "https://example.test/p.zip", 7)]


def test_download_says_so_when_sign_in_is_needed_and_no_extension_is_connected(monkeypatch):
    from alice.tools import browser_ext

    def need(url, wait):
        raise ff.NeedsBrowser("the server asks for sign-in (401)")

    monkeypatch.setattr(ff, "fetch", need)
    monkeypatch.setattr(browser_ext, "hub", lambda: None)
    with pytest.raises(ToolError, match=r"sign-in \(401\); you must be signed in .* extension isn't connected"):
        ff.download("https://example.test/p.zip")


# describe ----------------------------------------------------------------------------------------------------


def test_describe_complete_with_and_without_size():
    d = {"state": "complete", "file": "C:/D/a.exe", "bytes": 2_500_000}
    assert ff.describe(d) == "downloaded: C:/D/a.exe, 2.5 MB — open the installer/file at this path"
    assert ff.describe({**d, "bytes": 0}, opened=True).startswith("downloaded (not opened): C:/D/a.exe — ")


def test_describe_interrupted_raises_with_the_error():
    with pytest.raises(ToolError, match="cut off: timed out"):
        ff.describe({"state": "interrupted", "error": "timed out"})
    with pytest.raises(ToolError, match="cut off: unknown error"):
        ff.describe({"state": "interrupted", "error": ""})


def test_describe_in_progress_with_percent_and_browser_dialog():
    assert ff.describe({"state": "in_progress", "file": "/d/x.iso", "bytes": 25, "total": 100}) == (
        "still downloading %25: /d/x.iso (follow it with browser action=downloads; don't open it before it finishes)")
    assert ff.describe({"state": "in_progress", "url": "https://u.test/x"}).startswith(
        "still downloading: https://u.test/x (")
    assert "a save dialog may be open" in ff.describe({"state": "in_progress", "via": "browser", "file": ""})


# source_name -------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("url", "want"),
    [
        ("https://r.test/x?sp=r&rscd=attachment%3B+filename%3DSonora-Setup.exe", "Sonora-Setup.exe"),
        ("https://s3.test/o?response-content-disposition=attachment%3B%20filename%3D%22My%20App.dmg%22", "My App.dmg"),
        ("https://s3.test/o?response-content-disposition=attachment%3B%20filename*%3DUTF-8%27%27%C3%87%C4%B1kt%C4%B1.pdf",
         "Çıktı.pdf"),
        ("https://r.test/x?rscd=inline", "x"),
        ("https://r.test/dir/Plain%20Name.tar.gz?token=1", "Plain Name.tar.gz"),
    ],
)
def test_source_name_reads_signed_link_parameters(url, want):
    assert ff.source_name(url) == want
