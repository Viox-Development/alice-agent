"""The phone key gives full control of the computer through the phone server, so its file must never sit readable:
not to another user (file mode) and not to a sandboxed program (labelled while still empty)."""

from __future__ import annotations

import stat
import sys

import pytest

from alice import sandbox
from alice.app import phone
from alice.config import alice_home

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="file modes are POSIX")


def _key_file():
    return alice_home() / "phone-token"


def test_key_is_hidden_from_the_sandbox_before_it_is_written(monkeypatch):
    seen = []
    monkeypatch.setattr(sandbox, "hide_from_sandbox", lambda p: seen.append((p.name, p.read_bytes())) or True)
    phone.token(new=True)
    assert seen == [("phone-token", b"")]


@posix_only
@pytest.mark.parametrize("existing", [False, True])
def test_key_file_is_owner_only_from_the_moment_it_exists(monkeypatch, existing):
    from pathlib import Path

    if existing:  # an old key written with the default mode
        _key_file().parent.mkdir(parents=True, exist_ok=True)
        _key_file().write_text("x" * 32, encoding="utf-8")
        _key_file().chmod(0o644)
    modes = []
    real_chmod = Path.chmod

    def chmod(self, mode, *a, **kw):  # a chmod after the fact means the file existed with the umask's mode before it
        modes.append(stat.S_IMODE(self.stat().st_mode))
        return real_chmod(self, mode, *a, **kw)
    monkeypatch.setattr(Path, "chmod", chmod)
    monkeypatch.setattr(sandbox, "hide_from_sandbox", lambda p: modes.append(stat.S_IMODE(p.stat().st_mode)) or True)
    old = phone.os.umask(0o022)
    try:
        t = phone.token(new=True)
    finally:
        phone.os.umask(old)
    assert modes and set(modes) == {0o600}
    assert stat.S_IMODE(_key_file().stat().st_mode) == 0o600
    assert _key_file().read_text(encoding="utf-8") == t


def test_a_link_planted_as_the_key_file_is_not_followed(tmp_path):
    victim = tmp_path / "victim.txt"
    victim.write_text("keep me", encoding="utf-8")
    _key_file().parent.mkdir(parents=True, exist_ok=True)
    try:
        _key_file().symlink_to(victim)
    except OSError:
        pytest.skip("symlinks not available")
    t = phone.token(new=True)
    assert victim.read_text(encoding="utf-8") == "keep me"
    assert not _key_file().is_symlink() and _key_file().read_text(encoding="utf-8") == t


def test_a_key_written_by_another_process_in_between_is_replaced_once(monkeypatch):
    real_open = phone.os.open
    calls = []

    def racing_open(path, flags, mode=0o777):
        calls.append(path)
        if len(calls) == 1:  # someone else created the file right after our unlink
            phone.os.close(real_open(path, flags, mode))
            raise FileExistsError(path)
        return real_open(path, flags, mode)
    monkeypatch.setattr(phone.os, "open", racing_open)
    t = phone.token(new=True)
    assert len(calls) == 2 and phone.token() == t


def test_a_second_race_is_reported(monkeypatch):
    def always_taken(path, flags, mode=0o777):
        raise FileExistsError(path)
    monkeypatch.setattr(phone.os, "open", always_taken)
    with pytest.raises(FileExistsError):
        phone.token(new=True)
