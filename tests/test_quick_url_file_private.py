"""The quick bar's URL file (alice/app/quick.py) carries the server token, so it must never be readable by other
users, not even for the moment between writing it and tightening its mode."""

from __future__ import annotations

import os
import stat
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from alice.app import quick
from alice.config import Config, default_config_dict

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX file modes")


class FakeServer:
    def __init__(self, state, owns_state=True):
        self.httpd = SimpleNamespace(server_address=("127.0.0.1", 5555))

    def start(self):
        return self

    def stop(self):
        pass


@pytest.fixture
def open_umask(monkeypatch):
    """No umask help, and a Path.chmod that does nothing, so only the way the file is opened decides its mode."""
    old = os.umask(0)
    monkeypatch.setattr(Path, "chmod", lambda self, mode, **kw: None)
    monkeypatch.setattr("alice.app.server.AppServer", FakeServer)
    yield
    os.umask(old)


def make_qb():
    return quick.QuickBar(Config(default_config_dict()), state=SimpleNamespace(token="TOK"))


def mode(path):
    return stat.S_IMODE(path.stat().st_mode)


def test_a_new_url_file_is_private_from_the_start(open_umask):
    qb = make_qb()
    assert quick.url_file().read_text(encoding="utf-8") == qb.url
    assert mode(quick.url_file()) == 0o600


def test_an_old_readable_url_file_is_made_private_before_the_token_goes_in(open_umask):
    path = quick.url_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("http://127.0.0.1:1/quick?t=OLD", encoding="utf-8")  # umask 0: an old file others can read
    assert mode(path) & 0o044
    qb = make_qb()
    assert path.read_text(encoding="utf-8") == qb.url and mode(path) == 0o600
