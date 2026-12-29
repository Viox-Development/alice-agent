"""Edge paths of features (install runner, browsers, races) and plugins (settings, loading errors, `alice plugins`)."""

from __future__ import annotations

import sys
import threading
from types import SimpleNamespace

import pytest

from alice import features, plugins
from alice.config import Config, default_config_dict
from alice.tools import all_tools

PING = '''
from alice.plugins import Plugin
from alice.tools.base import Tool, ToolResult

class Ping(Tool):
    name = "ping_pong"
    description = "ping"
    def run(self, ctx, **a):
        return ToolResult("pong")

PLUGIN = Plugin(name="ping", tools=[Ping()], keywords=r"ping")
'''


def cfg(**section) -> Config:
    data = default_config_dict()
    data["plugins"].update(section)
    return Config(data)


def write(home, name, src):
    d = home / "plugins"
    d.mkdir(parents=True, exist_ok=True)
    (d / name).write_text(src, encoding="utf-8")


# ---- features --------------------------------------------------------------------------------------------------------

def test_core_counts_as_installed_when_autostart_or_running(monkeypatch, tmp_path):
    from alice.core import service

    core = features.BY_ID["core"]
    monkeypatch.setattr(features, "installed", features.installed)
    monkeypatch.setattr(features.importlib.util, "find_spec", lambda m: object())
    monkeypatch.setattr(service, "autostart_path", lambda: tmp_path / "missing.lnk")
    monkeypatch.setattr(service, "read_state", lambda: {})
    assert not features.installed(core, SimpleNamespace(data={}))
    monkeypatch.setattr(service, "read_state", lambda: {"running": True})
    assert features.installed(core, SimpleNamespace(data={}))
    (tmp_path / "missing.lnk").write_text("", encoding="utf-8")
    monkeypatch.setattr(service, "read_state", lambda: {})
    assert features.installed(core, SimpleNamespace(data={}))


def test_a_corrupt_wizard_state_reads_as_empty():
    features.set_wizard_state(wizard="pending")
    features._state_path().write_text("[1, 2]", encoding="utf-8")
    assert features.wizard_state() == {}
    features._state_path().write_text("{broken", encoding="utf-8")
    assert features.wizard_state() == {}


def test_pip_command_without_a_checkout_installs_the_package(monkeypatch, tmp_path):
    monkeypatch.setattr(features, "ROOT", tmp_path)
    cmd = features.pip_command(["voice"])
    assert cmd[-1].startswith("alice-harness[voice] @ git+https://github.com/") and "-e" not in cmd


@pytest.mark.parametrize("found, expected", [(set(), False), ({"chromium"}, True)])
def test_system_browser_on_linux_and_mac(monkeypatch, found, expected):
    monkeypatch.setattr(features, "WIN", False)
    monkeypatch.setattr(features.shutil, "which", lambda b: f"/usr/bin/{b}" if b in found else None)
    assert features.has_system_browser() is expected


def test_system_browser_on_windows_looks_in_program_files(monkeypatch):
    monkeypatch.setattr(features, "WIN", True)
    monkeypatch.setenv("ProgramFiles", r"C:\PF")
    monkeypatch.setenv("ProgramFiles(x86)", r"C:\PF86")
    monkeypatch.setenv("LOCALAPPDATA", r"C:\Users\h\AppData\Local")
    present: set[str] = set()
    monkeypatch.setattr(features, "Path", lambda p: SimpleNamespace(exists=lambda: p in present))
    assert not features.has_system_browser()
    present.add(r"C:\PF\Microsoft\Edge\Application\msedge.exe")
    assert features.has_system_browser()


def test_run_streaming_keeps_only_the_lines_that_say_what_happens():
    said = []
    script = "print('Collecting x'); print('noise'); print('Successfully installed x'); raise SystemExit(3)"
    assert features.run_streaming([sys.executable, "-c", script], said.append) == 3
    assert said == ["Collecting x", "Successfully installed x"]


def test_start_with_nothing_picked_is_refused():
    assert features.Installer(runner=lambda c, s: 0).start(["nope"]) == {"ok": False, "error": "no feature picked"}


def test_a_second_start_while_installing_is_refused(monkeypatch):
    # With the packages there already, the first start has nothing to install and is over before the second (#1676).
    monkeypatch.setattr(features, "installed", lambda f: False)
    gate = threading.Event()
    inst = features.Installer(runner=lambda c, s: gate.wait(60) and 0)
    try:
        assert inst.start(["computer"])["ok"]
        assert inst.start(["voice"]) == {"ok": False, "error": "an install is already running"}
    finally:
        gate.set()
        inst._thread.join(5)


def test_two_starts_arriving_together_start_one_install(monkeypatch):
    """The running check and the new thread are claimed under one lock; before, a second start that came in between
    them also saw no install running and started a second pip on the same environment."""
    inst = features.Installer(runner=lambda c, s: 0)
    real_thread = threading.Thread
    second: list[dict] = []
    made = []

    class Thread:
        def __init__(self, *a, **kw):
            made.append(self)
            if len(made) == 1:  # the second click arrives while the first is still being set up
                t = real_thread(target=lambda: second.append(inst.start(["voice"])))
                t.start()
                t.join(0.5)
                self.helper = t

        def start(self):
            pass

        def is_alive(self):
            return True

    # Only features sees the fake: patching threading.Thread itself also caught threads that other code in the same
    # process started meanwhile (macOS CI counted three made threads instead of one).
    monkeypatch.setattr(features, "threading", SimpleNamespace(Thread=Thread, Lock=threading.Lock))
    assert inst.start(["computer"])["ok"]
    made[0].helper.join(5)
    assert second == [{"ok": False, "error": "an install is already running"}]
    assert len(made) == 1


def test_browser_without_chrome_downloads_chromium(monkeypatch):
    have: set[str] = set()
    monkeypatch.setattr(features, "installed", lambda f, cfg=None: f.id in have)
    monkeypatch.setattr(features, "has_system_browser", lambda: False)
    calls = []

    def runner(cmd, say):
        calls.append(cmd)
        if "pip" in cmd:
            have.add("browser")
            return 0
        return 1  # the Chromium download fails

    inst = features.Installer(runner=runner)
    inst._run(["browser"], {})
    assert calls[-1][-3:] == ["playwright", "install", "chromium"]
    v = inst.view()
    assert v["state"] == "done" and v["done"] == ["browser"]
    assert "Chromium download failed; browser tools will retry when first used" in v["lines"]


def test_an_exception_without_text_shows_its_type(monkeypatch):
    monkeypatch.setattr(features, "installed", lambda f, cfg=None: False)

    def runner(cmd, say):
        raise KeyError

    inst = features.Installer(runner=runner)
    inst._run(["computer"], {})
    assert inst.view()["state"] == "error" and "KeyError" in inst.view()["error"]


def test_a_failed_uninstall_is_an_error(monkeypatch):
    inst = features.Installer(runner=lambda c, s: 1)
    inst._run([], {}, ["computer"])
    v = inst.view()
    assert v["state"] == "error" and v["error"].startswith("pip uninstall failed")


def test_catalog_hides_windows_only_features_elsewhere(monkeypatch):
    import dataclasses

    monkeypatch.setattr(features, "installed", lambda f, cfg=None: False)
    win_only = dataclasses.replace(features.BY_ID["computer"], id="winthing", windows_only=True)
    monkeypatch.setattr(features, "FEATURES", (*features.FEATURES, win_only))
    monkeypatch.setattr(features, "WIN", False)
    assert "winthing" not in [c["id"] for c in features.catalog()]
    monkeypatch.setattr(features, "WIN", True)
    assert "winthing" in [c["id"] for c in features.catalog()]


# ---- plugins ---------------------------------------------------------------------------------------------------------

def test_a_single_string_disables_that_plugin(isolated_home):
    """`disabled = "ping"` used to disable plugins named p, i, n and g, and leave ping on."""
    write(isolated_home, "ping.py", PING)
    assert "ping_pong" not in [t.name for t in all_tools(cfg(disabled="ping"))]
    assert plugins.errors() == []


def test_a_single_string_path_loads_that_plugin(isolated_home, tmp_path):
    """`paths = "~/x.py"` used to load one bogus path per character and report them all as errors."""
    extra = tmp_path / "ping.py"
    extra.write_text(PING, encoding="utf-8")
    assert "ping_pong" in [t.name for t in all_tools(cfg(paths=str(extra)))]
    assert plugins.errors() == []


def test_plugins_can_be_switched_off_entirely(isolated_home):
    write(isolated_home, "ping.py", PING)
    assert plugins.load_plugins(cfg(enabled=False)) == [] and plugins.active() == []


@pytest.mark.parametrize("src, error", [
    ("from alice.plugins import Plugin\ndef register():\n    return Plugin(name='reg')\n", None),
    ("from alice.plugins import Plugin\nPLUGINS = [Plugin(name='one'), Plugin(name='two')]\n", None),
    ("x = 1\n", "ValueError: no PLUGIN, PLUGINS or register() found"),
    ("PLUGIN = 'text'\n", "TypeError: expected a Plugin, got str"),
    ("raise RuntimeError('boom')\n", "RuntimeError: boom"),
])
def test_ways_a_plugin_file_is_read(isolated_home, src, error):
    write(isolated_home, "p.py", src)
    active = plugins.load_plugins(cfg())
    if error is None:
        assert active and plugins.errors() == []
    else:
        assert active == [] and plugins.errors() == [f"p.py: {error}"]
    assert "alice_plugin_p" in sys.modules or error is not None


def test_folder_plugins_and_skipped_entries(isolated_home):
    write(isolated_home, "_private.py", "raise RuntimeError('should not load')\n")
    write(isolated_home, "notes.txt", "x")
    pkg = isolated_home / "plugins" / "pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("from alice.plugins import Plugin\nPLUGIN = Plugin(name='pkg')\n",
                                     encoding="utf-8")
    (isolated_home / "plugins" / "empty").mkdir()
    assert [p.name for p in plugins.load_plugins(cfg())] == ["pkg"]
    assert plugins.errors() == []


def test_a_path_that_cannot_be_loaded_is_an_error(isolated_home, monkeypatch, tmp_path):
    monkeypatch.setattr(plugins.importlib.util, "spec_from_file_location", lambda *a, **kw: None)
    assert plugins.load_plugins(cfg(paths=[str(tmp_path / "x.py")])) == []
    assert plugins.errors()[0].startswith("x.py: ImportError: could not load:")


@pytest.mark.parametrize("src, error", [
    ("PLUGIN = Plugin(name='Bad Name')", "invalid name"),
    ("PLUGIN = Plugin(name='read_file')", "already in use"),
    ("PLUGINS = [Plugin(name='a'), Plugin(name='a')]", "already in use"),
    ("PLUGIN = Plugin(name='rx', keywords='(')", "broken keywords regex"),
])
def test_plugins_that_are_skipped(isolated_home, src, error):
    write(isolated_home, "p.py", "from alice.plugins import Plugin\n" + src + "\n")
    plugins.load_plugins(cfg(), reserved={"read_file"})
    assert any(error in e for e in plugins.errors()), plugins.errors()


def test_entry_points_are_loaded_and_errors_reported(isolated_home, monkeypatch):
    good = SimpleNamespace(name="good", load=lambda: plugins.Plugin(name="good"))
    mod = SimpleNamespace(name="mod", load=lambda: SimpleNamespace(PLUGIN=plugins.Plugin(name="mod")))

    def broken():
        raise ImportError("missing dep")

    bad = SimpleNamespace(name="bad", load=broken)
    monkeypatch.setattr(plugins, "_entry_points", lambda: [good, mod, bad])
    seen = []
    assert [p.name for p in plugins.load_plugins(cfg(), emit=seen.append)] == ["good", "mod"]
    assert plugins.errors() == ["bad: ImportError: missing dep"]
    assert seen[0] == "plugin error: bad: ImportError: missing dep"
    assert plugins.active()[1].source == "entry point mod"


def test_entry_point_lookup_failure_means_none(monkeypatch):
    import importlib.metadata

    def boom(**kw):
        raise RuntimeError("broken metadata")

    monkeypatch.setattr(importlib.metadata, "entry_points", boom)
    assert plugins._entry_points() == []


def test_a_failing_cleanup_does_not_stop_the_others(isolated_home):
    closed = []

    def bad(ctx):
        raise RuntimeError("cleanup failed")

    plugins._ACTIVE[:] = [plugins.Plugin(name="a", cleanup=bad), plugins.Plugin(name="b", cleanup=closed.append)]
    plugins.cleanup("ctx")
    assert closed == ["ctx"]


def test_plugins_new_creates_a_template_once(isolated_home, capsys):
    assert plugins.plugins_cmd(["new", "Bad Name"]) == 2
    assert plugins.plugins_cmd(["new", "my-tool"]) == 0
    path = isolated_home / "plugins" / "my_tool.py"
    assert path.is_file() and 'name="my_tool"' in path.read_text(encoding="utf-8")
    assert plugins.plugins_cmd(["new", "my-tool"]) == 1
    assert [p.name for p in plugins.load_plugins(cfg())] == ["my_tool"]


def test_plugins_list_shows_plugins_and_errors(isolated_home, capsys, monkeypatch):
    write(isolated_home, "ping.py", PING)
    write(isolated_home, "broken.py", "raise RuntimeError('boom')\n")
    monkeypatch.setattr("alice.config.load_config", cfg)
    assert plugins.plugins_cmd([]) == 1
    out = capsys.readouterr().out
    assert "ping" in out and "ping_pong" in out and "boom" in out


def test_plugins_list_without_plugins(isolated_home, capsys, monkeypatch):
    monkeypatch.setattr("alice.config.load_config", cfg)
    assert plugins.plugins_cmd([]) == 0
    assert "alice plugins new" in capsys.readouterr().out
