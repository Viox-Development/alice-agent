"""The less travelled paths of alice/selftools.py: the sandbox trial's failures, install's rollback, the wrapper's
edge cases and the registry helpers' unknown names."""
from __future__ import annotations

import subprocess
from types import SimpleNamespace

import pytest

from alice import plugins, sandbox, selftools
from alice.tools.base import ToolError, ToolResult

NO_NET = {"network": [], "folders": [], "apps": [], "asks_each_time": False}
GOOD = '''
from alice.plugins import Plugin
from alice.tools.base import READ, Tool, ToolContext, ToolResult, obj


class Echo(Tool):
    name = "echo_say"
    description = "Echoes."
    parameters = obj({}, [])
    risk = READ

    def run(self, ctx: ToolContext) -> ToolResult:
        return ToolResult("hi")


PLUGIN = Plugin(name="echo", tools=[Echo()], description="echo", keywords=r"echo")
'''


@pytest.fixture(autouse=True)
def clean_pending():
    selftools._PENDING.clear()
    yield
    selftools._PENDING.clear()


@pytest.fixture
def staging(tmp_path, monkeypatch):
    d = tmp_path / "stage"
    d.mkdir()
    monkeypatch.setattr(selftools, "staging_dir", lambda name: d)
    monkeypatch.setattr(sandbox, "scrub_env", lambda env, ctx: {})
    return d


# ------------------------------------------------------------------ manifest
def test_apps_are_described_in_english():
    m = selftools.normalize_manifest({"apps": ["notepad"], "asks_each_time": True})
    assert selftools.describe_access(m) == "app: notepad; asks for approval on every use as well"


def test_open_with_a_write_mode_keyword_counts_as_writing():
    probs = selftools.check_code("open('x.txt', mode='w')\nPLUGIN = 1", "echo", selftools.normalize_manifest({}))
    assert any("folders is empty" in p for p in probs)
    assert selftools.check_code("open('x.txt', mode='r')\nPLUGIN = 1", "echo", selftools.normalize_manifest({})) == []


# ---------------------------------------------------------------------- trial
def test_run_tests_clears_old_files_and_reports_a_sandbox_failure(staging, monkeypatch):
    (staging / "stale.py").write_text("x = 1", encoding="utf-8")

    def broken(argv, d, ctx):
        raise RuntimeError("no bwrap")

    monkeypatch.setattr(sandbox, "wrap", broken)
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("the test must not run unsandboxed"))
    ok, out = selftools.run_tests("echo", "src", "test", None)
    assert not ok and out == "the sandbox couldn't be set up; the test was not run: no bwrap"
    assert not (staging / "stale.py").exists()
    assert (staging / "echo.py").read_text(encoding="utf-8") == "src"


def test_run_tests_timeout_is_reported_in_english(staging, monkeypatch):
    monkeypatch.setattr(sandbox, "wrap", lambda argv, d, ctx: (argv, {}))

    def slow(argv, **kw):
        raise subprocess.TimeoutExpired(argv, kw["timeout"])

    monkeypatch.setattr(subprocess, "run", slow)
    ok, out = selftools.run_tests("echo", "src", "test", None, timeout=7)
    assert not ok and out == "the test did not finish in 7 s"


def test_run_tests_passes_output_and_exit_code(staging, monkeypatch):
    seen = {}
    monkeypatch.setattr(sandbox, "wrap", lambda argv, d, ctx: (["wrapped", *argv], {"BOX": "1"}))

    def fake(argv, **kw):
        seen.update(argv=argv, env=kw["env"], cwd=kw["cwd"])
        return SimpleNamespace(returncode=0, stdout="1 passed", stderr="")

    monkeypatch.setattr(subprocess, "run", fake)
    assert selftools.run_tests("echo", "src", "test", None) == (True, "1 passed")
    assert seen["argv"][0] == "wrapped" and seen["argv"][-1] == "test_echo.py"
    assert seen["env"]["BOX"] == "1" and seen["cwd"] == str(staging)


def test_prepare_needs_a_description_and_a_test(monkeypatch):
    monkeypatch.setattr(selftools, "run_tests", lambda *a, **k: pytest.fail("not tried without a test"))
    for desc, test in (("", "t"), ("says hi", "  ")):
        ok, msg = selftools.prepare("echo", "x", desc, NO_NET, GOOD, test, None)
        assert not ok and "are required" in msg


def test_approval_text_without_a_pending_tool():
    assert selftools.approval_text("echo") == "echo: no tool waiting for approval (action=test first)"


# -------------------------------------------------------------------- install
def _pending(monkeypatch, name="echo"):
    monkeypatch.setattr(selftools, "run_tests", lambda *a, **k: (True, "1 passed"))
    ok, msg = selftools.prepare(name, "x", "says hi", NO_NET, GOOD, "def test_x():\n    pass\n", None)
    assert ok, msg


def test_install_does_not_overwrite_an_existing_plugin(monkeypatch):
    _pending(monkeypatch)
    d = plugins.plugin_dir()
    d.mkdir(parents=True, exist_ok=True)
    (d / "echo.py").write_text("# someone else's", encoding="utf-8")
    with pytest.raises(ValueError, match="already exists"):
        selftools.install("echo")
    assert (d / "echo.py").read_text(encoding="utf-8") == "# someone else's"
    assert "echo" not in selftools.load_registry()


def test_install_rolls_back_when_the_plugin_fails_to_load(monkeypatch):
    _pending(monkeypatch)

    def boom(path):
        raise ImportError("bad plugin")

    monkeypatch.setattr(plugins, "_load_file", boom)
    with pytest.raises(ImportError, match="bad plugin"):
        selftools.install("echo")
    assert not (plugins.plugin_dir() / "echo.py").exists()
    assert "echo" not in selftools.load_registry()


# ------------------------------------------------------------------ monitoring
class _Tool:
    def __init__(self, result=None, exc=None):
        self.result, self.exc = result, exc

    def risk_for(self, args):
        return "read"

    def run(self, ctx, **kw):
        if self.exc:
            raise self.exc
        return self.result


def _registered(name="echo", **extra):
    selftools.save_registry({name: {"created": "2026-12-12 10:00", "uses": 0, "errors": 0, "last_error": "",
                                    "disabled": False, "manifest": NO_NET, "description": "says hi", **extra}})


def test_instrument_leaves_plugins_it_did_not_write_alone():
    t = _Tool(ToolResult("ok"))
    pl = SimpleNamespace(name="stranger", tools=[t])
    assert selftools.instrument([pl]) == [pl]
    assert not getattr(t, "_selftool", False)


def test_wrap_is_applied_once():
    _registered()
    t = _Tool(ToolResult("ok"))
    selftools._wrap("echo", t, False)
    first = t.run
    selftools._wrap("echo", t, False)
    assert t.run is first
    t.run(None)
    assert selftools.load_registry()["echo"]["uses"] == 1  # one wrapper, one count


def test_misuse_is_not_counted_as_the_tools_error():
    _registered()
    t = _Tool(exc=ToolError("bad argument"))
    selftools._wrap("echo", t, False)
    with pytest.raises(ToolError, match="bad argument"):
        t.run(None)
    info = selftools.load_registry()["echo"]
    assert info["errors"] == 0 and info["uses"] == 0


def test_an_error_result_counts_as_an_error():
    _registered()
    t = _Tool(ToolResult("the site is down", is_error=True))
    selftools._wrap("echo", t, False)
    assert t.run(None).is_error
    info = selftools.load_registry()["echo"]
    assert info["errors"] == 1 and info["last_error"] == "the site is down"


def test_registry_helpers_ignore_unknown_names(monkeypatch):
    _registered()
    assert selftools._update("ghost", disabled=True) is None
    selftools.record("ghost", error="boom")
    assert set(selftools.load_registry()) == {"echo"}
    got = selftools.remove("ghost")
    assert got == "ghost: not among the tools I wrote"


def test_listing_when_nothing_was_written_and_with_a_last_error():
    assert selftools.listing() == "I haven't written any tools of my own yet."
    _registered(last_error="RuntimeError: empty", errors=1, manifest={"apps": ["notepad"]})
    out = selftools.listing()
    assert ", last error: RuntimeError: empty." in out and "Access: app: notepad." in out


def test_remove_without_a_file_only_turns_it_off():
    _registered()
    got = selftools.remove("echo")
    assert got == "echo removed (the file is in the _kaldirilan folder)"
    info = selftools.load_registry()["echo"]
    assert info["disabled"] and info["removed"]


# ------------------------------------------------------------------ staging folder
@pytest.mark.parametrize("platform, xdg, want", [
    ("darwin", "", ("Library", "Caches")),
    ("linux", "ABS", ("xdg",)),
    ("linux", "relative/cache", (".cache",)),
])
def test_cache_dir_follows_the_platform(tmp_path, monkeypatch, platform, xdg, want):
    monkeypatch.setattr(selftools.sys, "platform", platform)
    monkeypatch.setattr(selftools.Path, "home", classmethod(lambda cls: tmp_path / "home"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xdg") if xdg == "ABS" else xdg)
    d = selftools._cache_dir()
    base = tmp_path if xdg == "ABS" else tmp_path / "home"
    assert d == base.joinpath(*want)


@pytest.mark.parametrize("is_win", [False, True])
def test_staging_dir_is_made_under_the_sandboxable_base(tmp_path, monkeypatch, is_win):
    monkeypatch.setattr(sandbox, "IS_WIN", is_win)
    monkeypatch.setattr(sandbox, "low_temp", lambda: tmp_path / "low")
    monkeypatch.setattr(selftools, "_cache_dir", lambda: tmp_path / "cache")
    d = selftools.staging_dir("echo")
    base = tmp_path / "low" if is_win else tmp_path / "cache" / "alice-selftools"
    assert d == base / "selftools" / "echo" and d.is_dir()
