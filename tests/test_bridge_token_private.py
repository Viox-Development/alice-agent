"""The browser bridge key must never sit readable on disk: not to another user (file mode) and not to a sandboxed
program (the label is set while the file is still empty)."""

from __future__ import annotations

import stat
import sys

import pytest

from alice import sandbox
from alice.tools import browser_bridge as bb

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="file modes are POSIX")


def test_key_is_hidden_from_the_sandbox_before_it_is_written(monkeypatch):
    seen = []
    monkeypatch.setattr(sandbox, "hide_from_sandbox", lambda p: seen.append(p.read_bytes()) or True)
    bb.write_token()
    assert seen == [b""]


@posix_only
def test_temp_file_is_owner_only_from_the_moment_it_exists(monkeypatch):
    modes = []
    real_chmod = bb.os.chmod

    def chmod(p, mode, *a, **kw):  # a chmod after the fact means the file existed with the umask's mode before it
        modes.append(stat.S_IMODE(bb.os.stat(p).st_mode))
        return real_chmod(p, mode, *a, **kw)
    monkeypatch.setattr(bb.os, "chmod", chmod)
    monkeypatch.setattr(sandbox, "hide_from_sandbox", lambda p: modes.append(stat.S_IMODE(p.stat().st_mode)) or True)
    old = bb.os.umask(0o022)
    try:
        bb.write_token()
    finally:
        bb.os.umask(old)
    assert modes and set(modes) == {0o600}
    assert stat.S_IMODE(bb.token_path().stat().st_mode) == 0o600


def test_a_planted_temp_name_is_not_followed(monkeypatch, tmp_path):
    # The old fixed temp name (.browser-bridge-token.<pid>.tmp) could be planted as a link to another file.
    home = bb.token_path().parent
    home.mkdir(parents=True, exist_ok=True)
    victim = tmp_path / "victim.txt"
    victim.write_text("keep me", encoding="utf-8")
    planted = home / f".browser-bridge-token.{bb.os.getpid()}.tmp"
    try:
        planted.symlink_to(victim)
    except OSError:
        pytest.skip("symlinks not available")
    token = bb.write_token()
    assert victim.read_text(encoding="utf-8") == "keep me"
    assert bb.read_token() == token


def test_failed_write_leaves_no_temp_file(monkeypatch):
    def boom(src, dst):
        raise OSError("disk full")
    monkeypatch.setattr(bb.os, "replace", boom)
    with pytest.raises(OSError, match="disk full"):
        bb.write_token()
    assert list(bb.token_path().parent.glob(".browser-bridge-token*")) == []
