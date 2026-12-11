"""A CLIProxyAPI archive whose files sit in one top folder (alice/app/cliproxy_setup.py) must still put the
binary straight into ~/.alice/cliproxy: also when that folder already holds the config, keys and accounts (a
reinstall), and also for the Windows zip."""

from __future__ import annotations

import io
import tarfile
import zipfile

import pytest

from alice.app import cliproxy_setup as cs


def tar_blob(files):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as t:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            t.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def zip_blob(files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    return buf.getvalue()


@pytest.fixture
def kept_home(tmp_path):
    home = tmp_path / "cliproxy"
    (home / "auths").mkdir(parents=True)
    (home / "auths" / "claude-me.json").write_text("{}", encoding="utf-8")
    (home / "config.yaml").write_text("config-version: 8\n", encoding="utf-8")
    (home / "keys.txt").write_text("api_key=alice-K\n", encoding="utf-8")
    (home / "cli-proxy-api").write_bytes(b"OLD")
    return home


@pytest.mark.parametrize("kind", ["tar.gz", "zip"])
def test_a_wrapped_archive_lands_in_the_home_next_to_the_kept_files(tmp_path, kept_home, kind):
    files = {"CLIProxyAPI_9.0.0/cli-proxy-api": b"NEW", "CLIProxyAPI_9.0.0/README.md": b"r"}
    archive = tmp_path / f"a.{kind}"
    archive.write_bytes(tar_blob(files) if kind == "tar.gz" else zip_blob(files))
    cs._extract(archive, kept_home)
    assert (kept_home / "cli-proxy-api").read_bytes() == b"NEW"
    assert (kept_home / "README.md").exists() and not (kept_home / "CLIProxyAPI_9.0.0").exists()
    assert (kept_home / "auths" / "claude-me.json").exists()
    assert (kept_home / "keys.txt").read_text(encoding="utf-8") == "api_key=alice-K\n"


def test_a_wrapped_zip_into_an_empty_home(tmp_path):
    archive = tmp_path / "a.zip"
    archive.write_bytes(zip_blob({"CLIProxyAPI/cli-proxy-api.exe": b"MZ"}))
    home = tmp_path / "cliproxy"
    cs._extract(archive, home)
    assert (home / "cli-proxy-api.exe").read_bytes() == b"MZ" and not (home / "CLIProxyAPI").exists()


def test_nothing_is_left_behind_next_to_the_home(tmp_path, kept_home):
    archive = tmp_path / "a.tar.gz"
    archive.write_bytes(tar_blob({"cli-proxy-api": b"NEW"}))
    before = set(tmp_path.iterdir())
    cs._extract(archive, kept_home)
    assert set(tmp_path.iterdir()) == before and (kept_home / "cli-proxy-api").read_bytes() == b"NEW"
