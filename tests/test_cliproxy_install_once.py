"""Two CLIProxyAPI installs at the same time (alice/app/cliproxy_setup.py), for example the Install button
pressed twice or pressed while ALICE installs the proxy at startup, must not download and unpack twice into the
same folder: the second one waits and then finds the proxy installed."""

from __future__ import annotations

import hashlib
import io
import tarfile
import threading
import time
import zipfile

from alice.app import cliproxy, cliproxy_setup as cs


def archive_for(name: str) -> bytes:
    buf = io.BytesIO()
    if name.endswith(".zip"):
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr(cliproxy.binary_name(), b"BIN")
    else:
        with tarfile.open(fileobj=buf, mode="w:gz") as t:
            info = tarfile.TarInfo(cliproxy.binary_name())
            info.size = 3
            t.addfile(info, io.BytesIO(b"BIN"))
    return buf.getvalue()


def test_a_second_install_waits_for_the_first(tmp_path, monkeypatch):
    home = tmp_path / "cliproxy"
    monkeypatch.setattr(cliproxy, "home", lambda: home)
    name = cs.asset_name("v1.0.0")
    blob = archive_for(name)
    downloads, first_in, go = [], threading.Event(), threading.Event()

    def download(url, dest):
        downloads.append(threading.current_thread().name)
        first_in.set()
        go.wait(5)
        dest.write_bytes(blob)
        return dest

    monkeypatch.setattr(cs, "_release_json", lambda v: {"assets": [{"name": name, "browser_download_url": "x"}]})
    monkeypatch.setattr(cs, "_find_checksums", lambda r: f"{hashlib.sha256(blob).hexdigest()}  {name}\n")
    monkeypatch.setattr(cs, "_download", download)
    results = {}

    def run(tag):
        results[tag] = cs.install("v1.0.0")

    a = threading.Thread(target=run, args=("a",), name="a")
    a.start()
    assert first_in.wait(5)
    b = threading.Thread(target=run, args=("b",), name="b")
    b.start()
    deadline = time.monotonic() + 0.5
    while len(downloads) < 2 and time.monotonic() < deadline:
        time.sleep(0.01)
    go.set()
    a.join(5)
    b.join(5)
    assert downloads == ["a"]
    assert results["a"]["ok"] and results["b"] == {"ok": True, "already": True, "path": str(home)}
