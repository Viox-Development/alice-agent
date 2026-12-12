"""Regression tests for two sandbox setup bugs: a project folder that holds ALICE's home, and a bwrap error that
isn't UTF-8."""
from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest

from alice import sandbox
from alice.config import alice_home


@pytest.fixture(autouse=True)
def fresh_probe(monkeypatch):
    monkeypatch.setattr(sandbox, "_probe", {})


def test_folder_holding_alice_home_is_not_a_sandbox_area(tmp_path):
    # isolated_home puts ALICE_HOME at tmp_path / "alice-home", as ALICE_HOME can put it inside a project
    assert alice_home().parent == tmp_path
    problem = sandbox.boxable(tmp_path)
    assert "contains a personal folder" in problem and str(alice_home().resolve()) in problem


def test_wrap_refuses_a_folder_holding_alice_home(monkeypatch, tmp_path):
    monkeypatch.setattr(sandbox, "backend", lambda: ("bwrap", ""))
    with pytest.raises(RuntimeError, match="contains a personal folder"):
        sandbox.wrap(["ls"], tmp_path, SimpleNamespace(config=None))


def test_sibling_project_folder_is_still_fine(tmp_path):
    proj = tmp_path / "proje"
    proj.mkdir()
    assert sandbox.boxable(proj) == ""


def test_bwrap_error_in_another_encoding_is_reported_not_raised(monkeypatch):
    monkeypatch.setattr(sandbox, "IS_WIN", False)
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(sandbox.shutil, "which", lambda name: "/usr/bin/bwrap")
    stderr = "bwrap: izin yok ç".encode("latin-1")
    monkeypatch.setattr(sandbox.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=1, stderr=stderr))
    name, problem = sandbox.backend()
    assert name == "bwrap" and problem.startswith("bwrap does not work: bwrap: izin yok")
