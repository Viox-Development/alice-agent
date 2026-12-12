"""The relay key is never in a file other local users can read, not even for a moment."""
from __future__ import annotations

import json
import os
import stat

import pytest

from alice.app import relay

pytestmark = pytest.mark.skipif(os.name != "posix", reason="file modes are a POSIX matter")
URL, KEY = "https://alice-relay.ornek.workers.dev", "k" * 32


def mode(p):
    return stat.S_IMODE(p.stat().st_mode)


@pytest.fixture(autouse=True)
def quiet_hide(monkeypatch):
    monkeypatch.setattr(relay, "_hide", lambda p: None)


def test_new_key_file_is_private_while_the_key_is_written(monkeypatch):
    seen = []
    real_fdopen = os.fdopen

    def spy(fd, *a, **k):
        seen.append(stat.S_IMODE(os.fstat(fd).st_mode))
        return real_fdopen(fd, *a, **k)

    monkeypatch.setattr(relay.os, "fdopen", spy)
    old = os.umask(0o022)
    try:
        relay.save_settings(URL, KEY)
    finally:
        os.umask(old)
    assert seen == [0o600]
    assert mode(relay.settings_path()) == 0o600


def test_key_file_stays_private_when_chmod_fails(monkeypatch):
    def no_chmod(self, m):
        raise OSError("not supported")

    monkeypatch.setattr(relay.Path, "chmod", no_chmod)
    old = os.umask(0o022)
    try:
        relay.save_settings(URL, KEY)
    finally:
        os.umask(old)
    assert mode(relay.settings_path()) == 0o600  # before: 0644, with the key in it


def test_old_world_readable_file_is_tightened_before_the_new_key_goes_in():
    p = relay.settings_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"url": URL, "key": "o" * 32}), encoding="utf-8")
    p.chmod(0o644)
    relay.save_settings(URL, KEY)
    assert mode(p) == 0o600 and relay.settings() == {"url": URL, "key": KEY}
