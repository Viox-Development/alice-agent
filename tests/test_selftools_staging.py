"""A written tool's test must run in a folder the sandbox accepts, or on Linux and macOS it never runs at all."""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from alice import sandbox, selftools
from alice.config import alice_home

GOOD = "def double(x):\n    return 2 * x\n"
GOOD_TEST = "from steam_x import double\n\n\ndef test_double():\n    assert double(2) == 4\n"


@pytest.fixture(autouse=True)
def posix_home(monkeypatch, tmp_path):
    monkeypatch.setattr(sandbox, "IS_WIN", False)
    monkeypatch.setattr(sandbox, "_probe", {})
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "user")  # HOME isn't read on Windows runners
    monkeypatch.delenv("XDG_CACHE_HOME", raising=False)


@pytest.mark.parametrize("platform", ["linux", "darwin"])
def test_staging_folder_is_a_sandbox_area(monkeypatch, platform):
    monkeypatch.setattr(sys, "platform", platform)
    d = selftools.staging_dir("steam_x")
    assert d.is_dir() and d.name == "steam_x"
    assert alice_home().resolve() not in d.resolve().parents
    assert sandbox.boxable(d) == ""


def test_linux_staging_uses_the_cache_folder(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "linux")
    assert selftools.staging_dir("a") == tmp_path / "user" / ".cache" / "alice-selftools" / "selftools" / "a"
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xdg"))
    assert selftools.staging_dir("a") == tmp_path / "xdg" / "alice-selftools" / "selftools" / "a"
    monkeypatch.setenv("XDG_CACHE_HOME", "relative/cache")  # not absolute: ignored, as the spec says
    assert selftools.staging_dir("a").parents[2] == tmp_path / "user" / ".cache"


def test_mac_staging_uses_library_caches(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "darwin")
    assert selftools.staging_dir("a") == tmp_path / "user" / "Library" / "Caches" / "alice-selftools" / "selftools" / "a"


def test_written_tool_test_really_runs_when_bwrap_is_there(monkeypatch):
    """Before, wrap() refused the staging folder (it was inside ALICE's home), so every trial ended with
    "the sandbox couldn't be set up" and make_tool could never save a tool on Linux or macOS."""
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(sandbox, "backend", lambda: ("bwrap", ""))
    real_wrap = sandbox.wrap

    def wrap_without_bwrap(argv, cwd, ctx):
        real_wrap(["true"], cwd, ctx)  # the real checks: raises if the folder is refused
        return argv, {}  # bwrap itself isn't installed here, so run the test directly

    monkeypatch.setattr(sandbox, "wrap", wrap_without_bwrap)
    ctx = SimpleNamespace(config=SimpleNamespace(agent={}))
    ok, out = selftools.run_tests("steam_x", GOOD, GOOD_TEST, ctx)
    assert ok, out
    assert "1 passed" in out
    assert Path(selftools.staging_dir("steam_x"), "steam_x.py").read_text(encoding="utf-8") == GOOD
