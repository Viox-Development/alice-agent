"""CLIProxyAPI installer paths the other tests don't reach (alice/app/cliproxy_setup.py): the GitHub release and
download calls, zip and wrapped tar archives, the Windows key file, a .env that can't be written, and the
install, install_async and ensure_installed branches.

Offline: httpx, the release and the download are faked."""

from __future__ import annotations

import gzip
import hashlib
import io
import os
import tarfile
import threading
import zipfile

import httpx
import pytest

from alice.app import cliproxy, cliproxy_setup as cs


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "cliproxy"
    monkeypatch.setattr(cliproxy, "home", lambda: h)
    return h


# Both builders give the same bytes on every call: the release fixture builds the archive once for checksums.txt
# and again for the download, so a timestamp (gzip header mtime, zip entry date) that crossed a second made the
# checksum differ.
def tar_blob(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as t:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            t.addfile(info, io.BytesIO(data))
    return gzip.compress(buf.getvalue(), mtime=0)


def zip_blob(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in files.items():
            z.writestr(zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0)), data)
    return buf.getvalue()


# ---------------------------------------------------------------- GitHub calls


class FakeResponse:
    def __init__(self, json=None, text="", chunks=(), status=200):
        self._json, self.text, self._chunks, self.status = json, text, list(chunks), status

    def raise_for_status(self):
        if self.status >= 400:
            raise httpx.HTTPStatusError("bad", request=httpx.Request("GET", "https://x"),
                                        response=httpx.Response(self.status))

    def json(self):
        return self._json

    def iter_bytes(self):
        return iter(self._chunks)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeClient:
    calls: list = []
    answer = FakeResponse()

    def __init__(self, **kw):
        self.kw = kw

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def get(self, url, headers=None):
        FakeClient.calls.append((url, headers, self.kw))
        return FakeClient.answer


@pytest.fixture
def client(monkeypatch):
    FakeClient.calls = []
    monkeypatch.setattr(cs.httpx, "Client", FakeClient)
    return FakeClient


def test_release_json_asks_github_for_the_tag(client):
    client.answer = FakeResponse(json={"tag_name": "v8.0.57", "assets": []})
    assert cs._release_json("v8.0.57") == {"tag_name": "v8.0.57", "assets": []}
    url, headers, kw = client.calls[0]
    assert url == "https://api.github.com/repos/router-for-me/CLIProxyAPI/releases/tags/v8.0.57"
    assert headers["User-Agent"] == "ALICE" and kw["timeout"] == cs._TIMEOUT


def test_release_json_raises_on_a_missing_tag(client):
    client.answer = FakeResponse(status=404)
    with pytest.raises(httpx.HTTPStatusError):
        cs._release_json("v0.0.0")


def test_checksums_are_fetched_from_the_release(client):
    client.answer = FakeResponse(text="abc  file.tar.gz\n")
    release = {"assets": [{"name": "x.zip"}, {"name": "checksums.txt", "browser_download_url": "https://dl/sums"}]}
    assert cs._find_checksums(release) == "abc  file.tar.gz\n"
    url, _headers, kw = client.calls[0]
    assert url == "https://dl/sums" and kw["follow_redirects"] is True


def test_a_release_without_checksums_is_refused(client):
    with pytest.raises(FileNotFoundError, match="checksums.txt"):
        cs._find_checksums({"assets": [{"name": "x.zip"}]})
    with pytest.raises(FileNotFoundError):
        cs._find_checksums({"assets": None})
    assert client.calls == []


def test_download_streams_into_a_new_folder(tmp_path, monkeypatch):
    seen = {}

    def stream(method, url, **kw):
        seen.update(method=method, url=url, **kw)
        return FakeResponse(chunks=[b"ab", b"cd"])

    monkeypatch.setattr(cs.httpx, "stream", stream)
    dest = tmp_path / "deep" / "a.tar.gz"
    assert cs._download("https://dl/a.tar.gz", dest) == dest
    assert dest.read_bytes() == b"abcd"
    assert seen["method"] == "GET" and seen["follow_redirects"] is True and seen["headers"] == {"User-Agent": "ALICE"}


def test_asset_url_needs_the_exact_name():
    release = {"assets": [{"name": "a.zip", "browser_download_url": "https://dl/a.zip"}, {"name": "b.zip"}]}
    assert cs._asset_url(release, "a.zip") == "https://dl/a.zip"
    assert cs._asset_url(release, "b.zip") == ""
    with pytest.raises(FileNotFoundError, match="c.zip is not in this release"):
        cs._asset_url(release, "c.zip")
    with pytest.raises(FileNotFoundError):
        cs._asset_url({}, "a.zip")


def test_asset_name_defaults_to_this_machine(monkeypatch):
    monkeypatch.setattr(cs.platform, "system", lambda: "Linux")
    monkeypatch.setattr(cs.platform, "machine", lambda: "x86_64")
    assert cs.asset_name(" V1.2.3 ") == "CLIProxyAPI_1.2.3_linux_amd64.tar.gz"


def test_checksum_line_in_binary_mode():
    assert cs.checksum_for("ABCDEF *file.zip\n\nshort\n", "file.zip") == "abcdef"


# ---------------------------------------------------------------- archives


def test_zip_is_extracted_in_place(tmp_path):
    archive = tmp_path / "a.zip"
    archive.write_bytes(zip_blob({"cli-proxy-api.exe": b"MZ", "docs/README.md": b"r"}))
    dest = tmp_path / "out"
    cs._extract(archive, dest)
    assert (dest / "cli-proxy-api.exe").read_bytes() == b"MZ" and (dest / "docs" / "README.md").exists()


def test_a_wrapped_tar_is_moved_up_into_an_empty_folder(tmp_path):
    archive = tmp_path / "a.tar.gz"
    archive.write_bytes(tar_blob({"CLIProxyAPI/cli-proxy-api": b"ELF", "CLIProxyAPI/README.md": b"r"}))
    dest = tmp_path / "out"
    cs._extract(archive, dest)
    assert sorted(p.name for p in dest.iterdir()) == ["README.md", "cli-proxy-api"]


def test_a_flat_tar_is_left_as_it_is(tmp_path):
    archive = tmp_path / "a.tar.gz"
    archive.write_bytes(tar_blob({"cli-proxy-api": b"ELF", "README.md": b"r"}))
    dest = tmp_path / "out"
    cs._extract(archive, dest)
    assert (dest / "cli-proxy-api").read_bytes() == b"ELF"


def _tar(path, *entries):
    with tarfile.open(path, "w:gz") as t:
        for name, more in entries:
            info = tarfile.TarInfo(name)
            body = more.pop("body", b"")
            info.size = len(body)
            for k, v in more.items():
                setattr(info, k, v)
            t.addfile(info, io.BytesIO(body))
    return path


def test_a_python_without_the_tar_filter_unpacks_the_same(tmp_path, monkeypatch):
    """Python 3.11.0 to 3.11.3 have no tarfile.data_filter."""
    monkeypatch.delattr(tarfile, "data_filter")
    archive = _tar(tmp_path / "a.tar.gz", ("docs", {"type": tarfile.DIRTYPE}), ("docs/README.md", {"body": b"r", "mode": 0o644}),
                   ("cli-proxy-api", {"body": b"ELF", "mode": 0o4755}))
    dest = tmp_path / "out"
    cs._extract(archive, dest)
    assert (dest / "docs" / "README.md").read_bytes() == b"r" and (dest / "cli-proxy-api").read_bytes() == b"ELF"
    if os.name != "nt":
        assert (dest / "cli-proxy-api").stat().st_mode & 0o7777 == 0o755  # runnable, and the setuid bit is dropped
        assert (dest / "docs" / "README.md").stat().st_mode & 0o7777 == 0o644


@pytest.mark.parametrize("entry", [("../out.txt", {"body": b"x"}), ("/out.txt", {"body": b"x"}),
                                   ("link", {"type": tarfile.SYMTYPE, "linkname": "/etc/passwd"})])
def test_a_python_without_the_tar_filter_refuses_what_leaves_the_folder(tmp_path, monkeypatch, entry):
    monkeypatch.delattr(tarfile, "data_filter")
    archive = _tar(tmp_path / "a.tar.gz", (entry[0], dict(entry[1])))
    with pytest.raises(ValueError, match="unsafe entry"):
        cs._extract(archive, tmp_path / "out")
    assert not (tmp_path / "out.txt").exists() and not list((tmp_path / "out").iterdir())


# ---------------------------------------------------------------- keys and config


def test_windows_key_file_is_written_plainly(tmp_path, monkeypatch):
    monkeypatch.setattr(cs.os, "name", "nt")
    path = tmp_path / "keys.txt"
    cs._write_private(path, "api_key=x\n")
    assert path.read_text(encoding="utf-8") == "api_key=x\n"


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes")
def test_an_old_readable_key_file_is_made_private(tmp_path):
    path = tmp_path / "keys.txt"
    path.write_text("old", encoding="utf-8")
    path.chmod(0o644)
    cs._write_private(path, "new")
    assert path.read_text(encoding="utf-8") == "new" and path.stat().st_mode & 0o777 == 0o600


def test_config_points_at_the_home_with_forward_slashes(tmp_path):
    cs._write_config(tmp_path, {"api_key": "alice-A", "management_key": "M"})
    text = (tmp_path / "config.yaml").read_text(encoding="utf-8")
    assert f'auth-dir: "{str(tmp_path).replace(chr(92), "/")}/auths"' in text
    assert 'secret-key: "M"' in text and '- "alice-A"' in text and 'host: "127.0.0.1"' in text


def test_half_written_keys_are_replaced(home):
    home.mkdir(parents=True)
    (home / "keys.txt").write_text("api_key=alice-old\nnot a key line\n", encoding="utf-8")
    keys = cs.ensure_config()
    assert keys["api_key"] != "alice-old" and keys["api_key"].startswith("alice-") and keys["management_key"]
    assert (home / "auths").is_dir()


def test_existing_keys_and_env_value_are_kept(home, monkeypatch):
    import alice.config as config

    home.mkdir(parents=True)
    (home / "keys.txt").write_text("api_key = alice-K\nmanagement_key=M\n", encoding="utf-8")
    written = []
    monkeypatch.setattr(config, "read_env", lambda: {"CLIPROXY_API_KEY": "already"})
    monkeypatch.setattr(config, "set_env_value", lambda k, v: written.append((k, v)))
    assert cs.ensure_config() == {"api_key": "alice-K", "management_key": "M"}
    assert written == [] and '- "alice-K"' in (home / "config.yaml").read_text(encoding="utf-8")


def test_an_unwritable_env_file_does_not_stop_the_setup(home, monkeypatch):
    import alice.config as config

    def boom(k, v):
        raise PermissionError(".env is read-only")

    monkeypatch.setattr(config, "read_env", lambda: {})
    monkeypatch.setattr(config, "set_env_value", boom)
    keys = cs.ensure_config()
    assert keys["api_key"] and (home / "config.yaml").exists()


# ---------------------------------------------------------------- install


@pytest.fixture
def release(home, monkeypatch):
    """A release for this machine; box["files"] is what the archive holds."""
    box = {"files": {cliproxy.binary_name(): b"BIN"}, "versions": [], "downloads": 0}

    def blob():
        name = cs.asset_name("v1.0.0")
        return name, (zip_blob if name.endswith(".zip") else tar_blob)(box["files"])

    def release_json(version):
        box["versions"].append(version)
        return {"assets": [{"name": cs.asset_name(version), "browser_download_url": "https://dl/x"}]}

    def find_checksums(rel):
        name, data = blob()
        return f"{hashlib.sha256(data).hexdigest()}  {cs.asset_name(box['versions'][-1])}\n"

    def download(url, dest):
        box["downloads"] += 1
        dest.write_bytes(blob()[1])
        return dest

    class Pins(dict):
        def __missing__(self, name):  # read when asked: a test may change what the archive holds
            return hashlib.sha256(blob()[1]).hexdigest()

    monkeypatch.setattr(cs, "PINNED_VERSION", "v1.0.0")
    monkeypatch.setattr(cs, "PINNED_SHA256", Pins())
    monkeypatch.setattr(cs, "_release_json", release_json)
    monkeypatch.setattr(cs, "_find_checksums", find_checksums)
    monkeypatch.setattr(cs, "_download", download)
    return box


def test_install_logs_progress_and_marks_the_binary_runnable(release, home):
    lines = []
    res = cs.install(log=lines.append)
    assert res == {"ok": True, "version": "v1.0.0", "path": str(home)}
    assert release["versions"] == ["v1.0.0"] and len(lines) == 3
    if os.name != "nt":
        assert (home / cliproxy.binary_name()).stat().st_mode & 0o111 == 0o111


@pytest.mark.parametrize("asked", ["latest", "  ", "LATEST"])
def test_latest_or_blank_means_the_pinned_version(release, asked):
    assert cs.install(asked)["version"] == "v1.0.0"


def test_an_installed_proxy_is_not_downloaded_again(release, home):
    home.mkdir(parents=True)
    (home / cliproxy.binary_name()).write_bytes(b"OLD")
    assert cs.install() == {"ok": True, "already": True, "path": str(home)}
    assert release["downloads"] == 0 and (home / "config.yaml").exists()


def test_force_downloads_again(release, home):
    home.mkdir(parents=True)
    (home / cliproxy.binary_name()).write_bytes(b"OLD")
    assert cs.install(force=True)["ok"] and release["downloads"] == 1
    assert (home / cliproxy.binary_name()).read_bytes() == b"BIN"


def test_an_archive_without_the_binary_is_reported(release, home):
    release["files"] = {"README.md": b"r"}
    assert cs.install() == {"ok": False, "error": "cli-proxy-api not found in the archive"}
    assert not (home / "config.yaml").exists()


def test_the_pinned_version_is_checked_against_the_hash_in_the_code(release, home, monkeypatch):
    # The release's checksums.txt agrees with the download here, and still doesn't decide.
    monkeypatch.setattr(cs, "PINNED_SHA256", {cs.asset_name("v1.0.0"): "0" * 64})
    res = cs.install()
    assert not res["ok"] and "is not the file ALICE expects for v1.0.0" in res["error"]
    assert not (home / cliproxy.binary_name()).exists()


def test_a_version_set_by_hand_is_checked_against_its_release(release, monkeypatch):
    monkeypatch.setattr(cs, "PINNED_SHA256", {})
    assert cs.install("v2.0.0")["ok"]


def test_every_platform_has_a_hash_for_the_pinned_version():
    """Fails after PINNED_VERSION is raised until PINNED_SHA256 has that version's six files: take each digest from
    `gh api repos/router-for-me/CLIProxyAPI/releases/tags/<version>` and check it against the release's
    checksums.txt."""
    wanted = {cs.asset_name(cs.PINNED_VERSION, system, machine)
              for system in ("Windows", "Darwin", "Linux") for machine in ("x86_64", "arm64")}
    assert set(cs.PINNED_SHA256) == wanted
    assert all(len(h) == 64 and set(h) <= set("0123456789abcdef") for h in cs.PINNED_SHA256.values())


def test_install_async_runs_in_a_named_thread(monkeypatch):
    done = threading.Event()
    seen = {}

    def install(version, log=None):
        seen.update(version=version, log=log, thread=threading.current_thread().name)
        done.set()

    monkeypatch.setattr(cs, "install", install)
    assert cs.install_async("v2") == {"ok": True, "started": True}
    assert done.wait(5)
    assert seen == {"version": "v2", "log": cs._log, "thread": "alice-cliproxy-install"}
    assert cs._log("ignored") is None


def test_ensure_installed_installs_only_when_missing(home, monkeypatch):
    calls = []
    monkeypatch.setattr(cs, "install", lambda version: calls.append(version) or {"ok": True, "version": version})
    assert cs.ensure_installed("v3") == {"ok": True, "version": "v3"} and calls == ["v3"]
    home.mkdir(parents=True, exist_ok=True)
    (home / cliproxy.binary_name()).write_bytes(b"BIN")
    assert cs.ensure_installed("v3") == {"ok": True, "already": True} and calls == ["v3"]
    assert (home / "keys.txt").exists()
