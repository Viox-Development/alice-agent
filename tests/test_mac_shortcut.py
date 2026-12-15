"""macOS: the ALICE.app launcher made with osacompile."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from alice.app import window


def test_mac_shortcut(monkeypatch, tmp_path):
    monkeypatch.setattr(window.sys, "platform", "darwin")
    monkeypatch.setattr(window.Path, "home", lambda: tmp_path)
    monkeypatch.setattr(window.shutil, "which", lambda name: "/usr/bin/osacompile")
    seen = []
    monkeypatch.setattr(window.subprocess, "run", lambda cmd, **kw: seen.append(cmd) or SimpleNamespace(returncode=0, stderr=""))
    assert window.create_shortcut() == [tmp_path / "Applications" / "ALICE.app"]
    # Other threads can call subprocess.run while this test runs; only look at the osacompile call.
    calls = [c for c in seen if c and str(c[0]).endswith("osacompile")]
    assert len(calls) == 1
    assert calls[0][:3] == ["/usr/bin/osacompile", "-o", str(tmp_path / "Applications" / "ALICE.app")]
    assert "-m alice app" in calls[0][-1] and calls[0][-1].startswith("do shell script ")


def test_launcher_script_quotes_the_python_path():
    s = window.mac_launcher_script("/Users/a b/.venv/bin/python")
    assert s == 'do shell script "\'/Users/a b/.venv/bin/python\' -m alice app > /dev/null 2>&1 &"'


def test_compile_mac_app_passes_each_line_as_its_own_e(monkeypatch, tmp_path):
    # The .dmg build (installer/macos/build_dmg.py) compiles a multi-line script with the same function.
    monkeypatch.setattr(window.shutil, "which", lambda name: "/usr/bin/osacompile")
    seen = []
    monkeypatch.setattr(window.subprocess, "run", lambda cmd, **kw: seen.append(cmd) or SimpleNamespace(returncode=0, stderr=""))
    app = tmp_path / "out" / "ALICE.app"
    assert window.compile_mac_app(app, "set a to 1\ntry\n\tbeep\nend try\n") == app
    assert app.parent.is_dir()
    calls = [c for c in seen if c and str(c[0]).endswith("osacompile")]
    assert calls == [["/usr/bin/osacompile", "-o", str(app), "-e", "set a to 1", "-e", "try", "-e", "\tbeep",
                      "-e", "end try"]]


def test_compile_mac_app_reports_osacompile_errors(monkeypatch, tmp_path):
    monkeypatch.setattr(window.shutil, "which", lambda name: "/usr/bin/osacompile")
    monkeypatch.setattr(window.subprocess, "run", lambda cmd, **kw: SimpleNamespace(returncode=1, stderr="syntax error\n"))
    with pytest.raises(RuntimeError, match="syntax error"):
        window.compile_mac_app(tmp_path / "ALICE.app", "bogus")
    monkeypatch.setattr(window.shutil, "which", lambda name: None)
    with pytest.raises(RuntimeError):
        window.compile_mac_app(tmp_path / "ALICE.app", "beep")
