"""Covers the fallback and failure paths of alice/deps.py that test_deps.py leaves out."""

from __future__ import annotations

import subprocess
import sys
import types
from types import SimpleNamespace

import pytest

from alice import deps, updater


def _ok(cmd, **kw):
    return SimpleNamespace(returncode=0, stdout="", stderr="")


@pytest.fixture
def repo(monkeypatch, tmp_path):
    """A REPO with a pyproject.toml, so heal gets past its first check."""
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "demo"\n', encoding="utf-8")
    monkeypatch.setattr(deps, "REPO", tmp_path)
    monkeypatch.setattr(updater, "installed_extras", lambda: [])
    return tmp_path


# _pyproject


def test_pyproject_falls_back_to_tomli_without_tomllib(monkeypatch, tmp_path):
    (tmp_path / "pyproject.toml").write_text("x = 1\n", encoding="utf-8")
    monkeypatch.setattr(deps, "REPO", tmp_path)
    fake = types.ModuleType("tomli")
    fake.loads = lambda text: {"from": "tomli", "text": text}
    monkeypatch.setitem(sys.modules, "tomllib", None)  # import tomllib raises ImportError, as on 3.10
    monkeypatch.setitem(sys.modules, "tomli", fake)
    assert deps._pyproject() == {"from": "tomli", "text": "x = 1\n"}


# _applies


def test_applies_uses_pips_vendored_packaging(monkeypatch):
    pytest.importorskip("pip._vendor.packaging.markers")
    monkeypatch.setitem(sys.modules, "packaging.markers", None)
    assert deps._applies("sys_platform == 'not-a-real-platform'") is False
    assert deps._applies("python_version >= '3.0'") is True


def test_applies_fails_open_without_any_packaging(monkeypatch):
    monkeypatch.setitem(sys.modules, "packaging.markers", None)
    monkeypatch.setitem(sys.modules, "pip._vendor.packaging.markers", None)
    assert deps._applies("sys_platform == 'not-a-real-platform'") is True


# _name


@pytest.mark.parametrize("req, name, marker", [
    ("httpx>=0.27", "httpx", ""),
    ("pywinauto>=0.6.8; sys_platform == 'win32'", "pywinauto", " sys_platform == 'win32'"),
    ("uvicorn[standard]>=0.30", "uvicorn", ""),
    ("requests (>=2)", "requests", ""),
    ("zope.interface~=6.0", "zope.interface", ""),
    ("  padded  ", "padded", ""),
    ("transformers<5", "transformers", ""),
    ("pkg!=1.0", "pkg", ""),
    ("bare", "bare", ""),
])
def test_name_splits_requirement_and_marker(req, name, marker):
    assert deps._name(req) == (name, marker)


# missing


def test_missing_without_extras_asks_the_updater(monkeypatch):
    monkeypatch.setattr(deps, "_pyproject", lambda: {"project": {
        "dependencies": ["base-pkg"],
        "optional-dependencies": {"voice": ["sounddevice>=0.4"], "home": ["websockets>=13"]}}})
    monkeypatch.setattr(updater, "installed_extras", lambda: ["voice"])
    monkeypatch.setattr(deps, "_installed", lambda n: False)
    assert deps.missing() == {"": ["base-pkg"], "voice": ["sounddevice"]}


def test_missing_with_empty_pyproject_and_unknown_extra(monkeypatch):
    monkeypatch.setattr(deps, "_pyproject", lambda: {})
    monkeypatch.setattr(deps, "_installed", lambda n: False)
    assert deps.missing(["nope"]) == {}


def test_missing_skips_the_self_reference_extra(monkeypatch):
    monkeypatch.setattr(deps, "_pyproject", lambda: {"project": {
        "optional-dependencies": {"all": ["alice-harness[computer]", "extra-pkg"]}}})
    monkeypatch.setattr(deps, "_installed", lambda n: False)
    assert deps.missing(["all"]) == {"all": ["extra-pkg"]}


# install_command


def test_install_command_without_extras_is_the_bare_repo():
    assert deps.install_command([]) == f'"{sys.executable}" -m pip install -e "{deps.REPO}"'


def test_install_command_joins_several_extras():
    assert deps.install_command(["computer", "voice"]).endswith('[computer,voice]"')


# heal


def test_heal_without_pyproject_does_nothing(monkeypatch, tmp_path):
    monkeypatch.setattr(deps, "REPO", tmp_path)
    monkeypatch.setattr(deps, "missing", lambda extras=None: pytest.fail("should not look"))
    assert deps.heal(run=lambda *a, **k: pytest.fail("should not run")) == []


def test_heal_base_only_installs_the_bare_project(repo, monkeypatch):
    monkeypatch.setattr(deps, "missing", lambda extras=None: {"": ["httpx"]})
    ran = []
    got = deps.heal(run=lambda cmd, **kw: ran.append((cmd, kw)) or _ok(cmd))
    assert got == ["httpx"]
    cmd, kw = ran[0]
    assert cmd[-1] == "." and kw["cwd"] == str(repo) and kw["timeout"] == 900
    assert kw["creationflags"] == deps.NO_WINDOW


def test_heal_names_are_sorted_and_unique(repo, monkeypatch):
    monkeypatch.setattr(deps, "missing", lambda extras=None: {"voice": ["websockets", "av"], "home": ["websockets"]})
    ran = []
    got = deps.heal(run=lambda cmd, **kw: ran.append(cmd) or _ok(cmd))
    assert got == ["av", "websockets"]
    assert ran[0][-1] == ".[home,voice]"


@pytest.mark.parametrize("error", [OSError("no pip"), subprocess.TimeoutExpired(["pip"], 900)])
def test_heal_logs_when_pip_cannot_run(repo, monkeypatch, error):
    monkeypatch.setattr(deps, "missing", lambda extras=None: {"": ["httpx"]})
    logs = []

    def run(cmd, **kw):
        raise error

    assert deps.heal(logs.append, run=run) == []
    assert len(logs) == 2 and "kurulamad" in logs[-1]


def test_heal_logs_the_tail_of_pips_error(repo, monkeypatch):
    monkeypatch.setattr(deps, "missing", lambda extras=None: {"": ["httpx"]})
    logs = []
    long_err = "x" * 500 + "ERROR: no matching distribution\n"
    assert deps.heal(logs.append, run=lambda c, **k: SimpleNamespace(returncode=1, stdout="", stderr=long_err)) == []
    assert logs[-1].endswith("no matching distribution") and "x" * 400 not in logs[-1]


def test_heal_falls_back_to_stdout_when_stderr_is_empty(repo, monkeypatch):
    monkeypatch.setattr(deps, "missing", lambda extras=None: {"": ["httpx"]})
    logs = []
    assert deps.heal(logs.append, run=lambda c, **k: SimpleNamespace(returncode=2, stdout="out says no", stderr="")) == []
    assert logs[-1].endswith("out says no")


def test_heal_resets_the_cached_ocr_error(repo, monkeypatch):
    perceive = types.ModuleType("alice.reflex.perceive")
    perceive._ocr_error = "not installed"
    reflex = types.ModuleType("alice.reflex")
    reflex.perceive = perceive
    monkeypatch.setitem(sys.modules, "alice.reflex", reflex)
    monkeypatch.setitem(sys.modules, "alice.reflex.perceive", perceive)
    monkeypatch.setattr(deps, "missing", lambda extras=None: {"": ["rapidocr"]})
    assert deps.heal(run=_ok) == ["rapidocr"]
    assert perceive._ocr_error == ""


def test_heal_still_succeeds_when_ocr_module_is_missing(repo, monkeypatch):
    monkeypatch.setitem(sys.modules, "alice.reflex", None)  # from alice.reflex import perceive raises
    monkeypatch.setattr(deps, "missing", lambda extras=None: {"": ["httpx"]})
    logs = []
    assert deps.heal(logs.append, run=_ok) == ["httpx"]
    assert "kuruldu" in logs[-1]
