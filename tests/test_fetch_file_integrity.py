"""A download that the server cuts short, a broken Content-Length and two downloads of the same name."""

from __future__ import annotations

import http.server
import io
import threading
from email.message import Message
from pathlib import Path

import pytest

from alice.tools import fetch_file as ff


@pytest.fixture(autouse=True)
def _fresh_jobs(monkeypatch):
    monkeypatch.setattr(ff, "_JOBS", [])


@pytest.fixture
def server():
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):  # noqa: N802 - http.server name
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            if self.path == "/short.exe":  # promises 2000 bytes, sends 1000 and hangs up
                self.send_header("Content-Length", "2000")
                self.end_headers()
                self.wfile.write(b"M" * 1000)
            elif self.path == "/badlen.exe":
                self.send_header("Content-Length", "lots")
                self.end_headers()
                self.wfile.write(b"MZ")
            else:
                self.send_header("Content-Length", "4")
                self.end_headers()
                self.wfile.write(b"MZok")
            self.wfile.flush()
            self.close_connection = True

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()
    srv.server_close()


def test_a_download_cut_short_is_interrupted_not_complete(server, tmp_path):
    d = ff.fetch(f"{server}/short.exe", folder=tmp_path, wait=10)
    assert d["state"] == "interrupted"
    assert d["error"] == "the server stopped after 1000 of 2000 bytes"
    assert list(tmp_path.iterdir()) == []  # no half installer under the real name, no .part left


def test_a_full_download_still_completes(server, tmp_path):
    d = ff.fetch(f"{server}/ok.exe", folder=tmp_path, wait=10)
    assert d["state"] == "complete" and (tmp_path / "ok.exe").read_bytes() == b"MZok"


def test_a_broken_content_length_counts_as_unknown(server, tmp_path):
    d = ff.fetch(f"{server}/badlen.exe", folder=tmp_path, wait=10)
    assert d["state"] == "complete" and d["total"] == 0
    assert (tmp_path / "badlen.exe").read_bytes() == b"MZ"


@pytest.mark.parametrize(("value", "want"), [(None, 0), ("", 0), ("12", 12), ("-5", 0), ("1e3", 0), ("lots", 0)])
def test_length(value, want):
    headers = Message()
    if value is not None:
        headers["Content-Length"] = value
    assert ff._length(headers) == want


class Resp:
    def __init__(self, url):
        self.headers = Message()
        self.headers["Content-Type"] = "application/zip"
        self._url = url
        self._buf = io.BytesIO(b"PK" + url.encode())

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


def test_two_downloads_of_the_same_name_get_their_own_files(tmp_path, monkeypatch):
    """The second download picked its name before the first one's writer had created its .part file, so both
    wrote into the same file."""
    held: list[threading.Thread] = []
    real_thread = threading.Thread

    class LateThread(real_thread):
        def start(self):  # hold the writers until both downloads have picked a name
            held.append(self)

    monkeypatch.setattr(ff.threading, "Thread", LateThread)
    a = ff.fetch("https://a.test/setup.zip", folder=tmp_path, wait=0, opener=lambda req, timeout: Resp(req.full_url))
    b = ff.fetch("https://b.test/setup.zip", folder=tmp_path, wait=0, opener=lambda req, timeout: Resp(req.full_url))
    assert a["file"] != b["file"]
    for t in held:
        real_thread.start(t)
        t.join(5)
    assert Path(a["file"]).read_bytes() == b"PKhttps://a.test/setup.zip"
    assert Path(b["file"]).read_bytes() == b"PKhttps://b.test/setup.zip"


def test_reserve_skips_a_part_file_another_process_created(tmp_path, monkeypatch):
    real = ff._unique
    calls = []

    def racing_unique(folder, name):
        p = real(folder, name)
        if not calls:  # someone else creates the .part right after our check
            p.with_name(p.name + ".part").write_bytes(b"")
        calls.append(p)
        return p

    monkeypatch.setattr(ff, "_unique", racing_unique)
    got = ff._reserve(tmp_path, "x.bin")
    assert got == tmp_path / "x (1).bin" and len(calls) == 2
    assert (tmp_path / "x (1).bin.part").exists()


def test_reserve_keeps_the_file_inside_the_download_folder(tmp_path):
    from alice.tools import fetch_file as ff

    folder = tmp_path / "dl"
    folder.mkdir()
    p = ff._reserve(folder, "report.pdf")
    assert p.parent == folder.resolve() and p.with_name("report.pdf.part").exists()
    # a name that would point outside (here through a link in the folder) is refused, nothing is created outside
    outside = tmp_path / "outside"
    outside.mkdir()
    (folder / "escape.part").symlink_to(outside / "x.part")
    with pytest.raises(ValueError, match="leave the download folder"):
        ff._reserve(folder, "escape")
    assert not (outside / "x.part").exists()
