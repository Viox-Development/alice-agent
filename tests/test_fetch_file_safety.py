"""Which links the direct downloader opens, and names that would mislead the user or that Windows can't hold."""

from __future__ import annotations

import io
from email.message import Message
from pathlib import Path

import pytest

from alice.tools import fetch_file as ff
from alice.tools.base import ToolError


@pytest.fixture(autouse=True)
def _fresh_jobs(monkeypatch):
    monkeypatch.setattr(ff, "_JOBS", [])


def test_a_file_link_does_not_copy_a_local_file_into_downloads(tmp_path):
    secret = tmp_path / "home" / ".ssh" / "id_ed25519"
    secret.parent.mkdir(parents=True)
    secret.write_text("PRIVATE KEY")
    dl = tmp_path / "Downloads"
    with pytest.raises(ToolError, match="only http and https links can be downloaded, not file: links"):
        ff.fetch(secret.as_uri(), folder=dl)
    assert not dl.exists() or list(dl.iterdir()) == []
    assert ff.jobs() == []


@pytest.mark.parametrize(
    ("url", "scheme"),
    [("ftp://ftp.example.test/pub/tool.zip", "ftp"), ("data:application/octet-stream;base64,TVo=", "data"),
     ("FILE:///C:/Windows/win.ini", "file")],
)
def test_other_schemes_are_refused_before_anything_opens(tmp_path, url, scheme):
    def opener(req, timeout):
        raise AssertionError("must not open")

    with pytest.raises(ToolError, match=f"not {scheme}: links"):
        ff.fetch(url, folder=tmp_path, opener=opener)


def test_a_link_without_a_scheme_is_refused_with_a_clear_message(tmp_path):
    with pytest.raises(ToolError, match="no http:// or https://"):
        ff.fetch("example.test/a.zip", folder=tmp_path)


def test_download_refuses_a_file_link_too(tmp_path, monkeypatch):
    monkeypatch.setattr(ff, "downloads_dir", lambda: tmp_path)
    with pytest.raises(ToolError, match="not file: links"):
        ff.download((tmp_path / "x.txt").as_uri())


@pytest.mark.parametrize("scheme", ["http", "https", "HTTPS"])
def test_web_links_still_download(tmp_path, scheme):
    class Resp:
        headers = Message()

        def __init__(self, url):
            self._url = url
            self._buf = io.BytesIO(b"MZ")

        def geturl(self):
            return self._url

        def read(self, n=-1):
            return self._buf.read(n)

        def close(self):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            pass

    d = ff.fetch(f"{scheme}://example.test/tool.exe", folder=tmp_path, opener=lambda req, timeout: Resp(req.full_url))
    assert d["state"] == "complete" and Path(d["file"]).read_bytes() == b"MZ"


@pytest.mark.parametrize(
    ("name", "want"),
    [
        ("invoice\u202etxt.exe", "invoicetxt.exe"),  # shown as "invoiceexe.txt" before
        ("photo\u2066gpj.scr\u2069", "photogpj.scr"),
        ("\u200freport\u200e.pdf", "report.pdf"),
        ("a\u061cb.zip", "ab.zip"),
        ("del\x7fete.bin", "del_ete.bin"),
        ("Örnek Dosya.zip", "Örnek Dosya.zip"),
        ("نامه\u200cها.pdf", "نامه\u200cها.pdf"),  # a zero-width non-joiner is part of Persian spelling, not a trick
    ],
)
def test_safe_drops_direction_controls_that_hide_the_real_extension(name, want):
    assert ff._safe(name) == want


@pytest.mark.parametrize(
    ("name", "want"),
    [
        ("CON", "_CON"),
        ("nul.txt", "_nul.txt"),
        ("Aux.tar.gz", "_Aux.tar.gz"),
        ("com1.exe", "_com1.exe"),
        ("LPT9", "_LPT9"),
        (" prn.log ", "_prn.log"),
        ("console.exe", "console.exe"),
        ("nullsoft.exe", "nullsoft.exe"),
        ("com10.exe", "com10.exe"),
        ("my con.txt", "my con.txt"),
    ],
)
def test_safe_renames_windows_device_names(name, want):
    assert ff._safe(name) == want


def test_a_download_named_like_a_device_is_saved(tmp_path):
    class Resp:
        def __init__(self):
            self.headers = Message()
            self.headers["Content-Disposition"] = 'attachment; filename="NUL.zip"'
            self._buf = io.BytesIO(b"PK")

        def geturl(self):
            return "https://example.test/get"

        def read(self, n=-1):
            return self._buf.read(n)

        def close(self):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            pass

    d = ff.fetch("https://example.test/get", folder=tmp_path, opener=lambda req, timeout: Resp())
    assert Path(d["file"]).name == "_NUL.zip" and (tmp_path / "_NUL.zip").read_bytes() == b"PK"
