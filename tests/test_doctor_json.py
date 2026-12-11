"""`alice doctor --json` (#544): one JSON object for bug reports, with no secrets in it."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from alice import __version__, cli
from alice.config import alice_home
from alice.doctor import Check, doctor_report
from tests.conftest import make_config


def _fake_checks(monkeypatch, detail: str):
    checks = [
        Check("Memory", "ok", detail),
        Check("Google search", "fail", "the key was rejected", "add GEMINI_API_KEY"),
    ]
    monkeypatch.setattr("alice.doctor.run_all", lambda cfg, cwd=None, network=True: checks)
    return checks


def test_doctor_report_shape(monkeypatch, tmp_path):
    _fake_checks(monkeypatch, "3 notes")
    report = doctor_report(make_config({"brain": ["a:m"]}), tmp_path)
    assert report["version"] == __version__
    assert report["os"] and report["python"]
    assert report["checks"] == [
        {"name": "Memory", "status": "ok", "detail": "3 notes", "fix": ""},
        {"name": "Google search", "status": "fail", "detail": "the key was rejected", "fix": "add GEMINI_API_KEY"},
    ]


def test_doctor_report_scrubs_secrets_and_home(monkeypatch, isolated_home, tmp_path):
    # A key that leaked into a check detail (e.g. inside an error message) must not survive into the report,
    # and neither must full paths under the user's home or the ALICE home.
    monkeypatch.setenv("GEMINI_API_KEY", "sk-test-0000-fake-key")
    detail = (f"key sk-test-0000-fake-key was rejected; see {Path.home() / 'notes.txt'} "
              f"and {alice_home() / 'memory.db'}")
    _fake_checks(monkeypatch, detail)
    dumped = json.dumps(doctor_report(make_config({"brain": ["a:m"]}), tmp_path))
    assert "sk-test-0000-fake-key" not in dumped
    assert str(Path.home()) not in dumped and str(alice_home()) not in dumped
    assert "~" in dumped and "***" in dumped
    assert "GEMINI_API_KEY" in dumped  # the variable name stays: only its value is redacted


def test_doctor_json_flag_prints_valid_json(monkeypatch, isolated_home, tmp_path, capsys):
    _fake_checks(monkeypatch, "3 notes")
    assert cli.main(["doctor", "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["version"] == __version__ and len(report["checks"]) == 2
    assert all(set(c) == {"name", "status", "detail", "fix"} for c in report["checks"])


def test_doctor_json_flag_shows_in_help(capsys):
    with pytest.raises(SystemExit) as e:
        cli.main(["doctor", "--help"])
    assert e.value.code == 0
    assert "--json" in capsys.readouterr().out
