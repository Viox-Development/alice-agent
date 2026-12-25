"""The sign-in files (alice/keyfile.py): a file that can't be read, isn't JSON or is being changed by another process
never costs the user the sign-ins in it."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from alice import keyfile
from alice.connect import store
from alice.providers import chatgpt
from tests.test_chatgpt import tokens


@pytest.fixture(autouse=True)
def _short_patience(monkeypatch):
    monkeypatch.setattr(keyfile, "PATIENCE", 0.2)


def _in_use(monkeypatch, name: str, times: int) -> list[int]:
    """Reading this file fails that often, as it does on Windows while another process has it open."""
    real, left = Path.read_text, [times]

    def read_text(self, *a, **k):
        if self.name == name and left[0] > 0:
            left[0] -= 1
            raise PermissionError("in use")
        return real(self, *a, **k)

    monkeypatch.setattr(Path, "read_text", read_text)
    return left


def test_one_failed_read_keeps_every_connection(monkeypatch):
    store.save("spotify", refresh_token="r1")
    store.save("gmail:x", refresh_token="r2")
    _in_use(monkeypatch, "connect.json", 1)
    store.save("google_calendar", refresh_token="r3")
    assert store.names() == ["gmail:x", "google_calendar", "spotify"]


def test_a_file_that_stays_unreadable_is_not_overwritten(monkeypatch):
    store.save("spotify", refresh_token="r1")
    left = _in_use(monkeypatch, "connect.json", 10**6)
    with pytest.raises(OSError):
        store.save("google_calendar", refresh_token="r3")
    assert store.get("spotify") == {"refresh_token": "r1"}  # what was read last, not "not connected"
    left[0] = 0
    assert store.names() == ["spotify"]


def test_a_broken_file_is_put_aside_and_what_was_known_is_kept():
    from alice.sandbox import secret_paths

    store.save("spotify", refresh_token="r1")
    store.path().write_text('{"spotify": {"refresh_', encoding="utf-8")
    store.save("google_calendar", refresh_token="r3")
    assert store.names() == ["google_calendar", "spotify"]
    aside = list(store.path().parent.glob("connect.broken-*.json"))
    assert [p.read_text(encoding="utf-8") for p in aside] == ['{"spotify": {"refresh_']
    assert set(aside) <= set(secret_paths())  # a sandboxed command can't read it


def test_a_failed_read_keeps_the_chatgpt_accounts(monkeypatch):
    chatgpt.save_auth(tokens())
    _in_use(monkeypatch, "chatgpt-auth.json", 1)
    chatgpt.save_limits({"primary": {"used_percent": 40.0}})
    acc = chatgpt.load_auth()
    assert acc["refresh_token"] and acc["limits"]["primary"]["used_percent"] == 40.0


def test_a_note_that_cannot_be_saved_does_not_stop_the_answer(monkeypatch):
    chatgpt.save_auth(tokens())
    _in_use(monkeypatch, "chatgpt-auth.json", 10**6)
    chatgpt.save_limits({"primary": {"used_percent": 40.0}})
    assert chatgpt.logged_in()


def test_a_file_in_use_is_replaced_once_it_is_free(monkeypatch):
    real, left = os.replace, [2]

    def replace(a, b):
        if left[0]:
            left[0] -= 1
            raise PermissionError("in use")
        real(a, b)

    monkeypatch.setattr(os, "replace", replace)
    store.save("spotify", refresh_token="r1")
    assert store.names() == ["spotify"] and left == [0]
    assert not list(store.path().parent.glob(".connect-*"))


def test_two_processes_keep_each_others_changes():
    """The app and the core write the same file: none of the 300 entries may be lost."""
    code = ("import sys\nfrom alice.connect import store\n"
            "for i in range(100): store.save(f'{sys.argv[1]}{i}', refresh_token='r')\n")
    root = str(Path(keyfile.__file__).parents[1])
    env = {**os.environ, "PYTHONPATH": root}
    others = [subprocess.Popen([sys.executable, "-c", code, who], env=env, cwd=root) for who in ("a", "b")]
    for i in range(100):
        store.save(f"c{i}", refresh_token="r")
    assert [p.wait(60) for p in others] == [0, 0]
    assert len(json.loads(store.path().read_text(encoding="utf-8"))) == 300
