"""Edge paths of the single-Python record (alice/runtime.py) and undercover mode (alice/undercover.py)."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from alice import runtime, undercover


# ------------------------------------------------------------------ runtime
def test_gui_python_prefers_pythonw_on_windows(monkeypatch, tmp_path):
    monkeypatch.setattr(runtime.sys, "platform", "win32")
    exe = tmp_path / "python.exe"
    exe.write_text("")
    assert runtime.gui_python(exe) == exe  # no pythonw.exe next to it
    (tmp_path / "pythonw.exe").write_text("")
    assert runtime.gui_python(exe) == tmp_path / "pythonw.exe"


def test_same_is_false_when_a_path_cannot_be_resolved(monkeypatch):
    def boom(self, strict=False):
        raise OSError("too many links")

    monkeypatch.setattr(Path, "resolve", boom)
    assert runtime.same("/a/python", "/a/pythonw") is False


def test_windows_restart_is_detached(monkeypatch, tmp_path):
    monkeypatch.delenv(runtime.REEXEC_ENV, raising=False)
    other = tmp_path / "Python311" / "python.exe"
    other.parent.mkdir()
    other.write_text("")
    runtime.remember(other)
    monkeypatch.setattr(runtime.sys, "platform", "win32")
    started = []
    restarted = runtime.redirect_core(["run"], popen=lambda cmd, **k: started.append(k))
    assert restarted
    kwargs = started[0]
    assert kwargs["creationflags"] == 0x00000008 | 0x00000200 and "start_new_session" not in kwargs


def test_broken_record_reads_as_none():
    path = runtime._path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"python": 5}', encoding="utf-8")
    assert runtime.canonical() is None
    path.write_text('{"python": "/nowhere/python"}', encoding="utf-8")
    assert runtime.canonical() is None
    assert runtime.python() == runtime.gui_python(sys.executable)


# ------------------------------------------------------------------ undercover
@pytest.fixture(autouse=True)
def fresh_cache(monkeypatch):
    monkeypatch.setattr(undercover, "_public", {})


class API:
    def __init__(self, private=False, fail=False):
        self.private, self.fail, self.calls = private, fail, 0

    def get(self, path):
        self.calls += 1
        if self.fail:
            raise OSError("no network")
        return {"private": self.private}


def test_public_check_is_cached():
    api = API(private=True)
    assert undercover.is_public(api, "o/r") is False
    assert undercover.is_public(api, "o/r") is False
    assert api.calls == 1


def test_public_check_that_fails_assumes_public_and_asks_again():
    api = API(fail=True)
    assert undercover.is_public(api, "o/r") is True
    assert undercover.is_public(api, "o/r") is True
    assert api.calls == 2  # an unsure answer is not cached


def test_auto_mode_builds_the_github_api_from_config(monkeypatch):
    from alice.tools import github

    made = []

    class FakeAPI(API):
        def __init__(self, token):
            super().__init__(private=False)
            made.append(token)

    monkeypatch.setattr(github, "GitHubAPI", FakeAPI)
    monkeypatch.setattr(github, "github_token", lambda cfg: "tok")
    cfg = SimpleNamespace(data={"github": {"undercover": "auto"}})
    assert undercover.active(cfg, "o/acik") is True
    assert made == ["tok"]
    assert undercover.active(cfg, None) is False


def test_own_ids_edge_cases():
    undercover.remember_own()  # nothing to remember
    undercover.remember_own(0, None)  # empty ids are skipped
    assert not undercover._own_path().exists()
    assert undercover.is_own(None) is False and undercover.is_own(0) is False
    assert undercover.is_own("not a number") is False
    undercover.remember_own("7")
    assert undercover.is_own("7") and undercover.is_own(7)
