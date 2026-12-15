"""alice doctor --json (#544): one JSON object for a bug report, with no keys and ~ for the home folder."""

from __future__ import annotations

import json
from pathlib import Path

from alice import cli, doctor
from alice.doctor import Check, redact, report
from tests.conftest import make_config

FAKE_KEY = "sk-test-0000-fake-key-value"


def _fake_checks(monkeypatch, detail=""):
    home = str(Path.home())
    monkeypatch.setattr(doctor, "run_all", lambda cfg, cwd=None, network=True: [
        Check("Memory", "ok", f"3 notes in {home}/.alice/memory"),
        Check("Google search", "fail", detail or f"401 for key {FAKE_KEY}", "alice connect google"),
    ])
    monkeypatch.setattr(doctor, "probe_providers", lambda cfg, **kw: [
        {"name": "groq", "key": "var", "env": "GROQ_API_KEY", "model": "groq:m", "status": "fail",
         "detail": f"rejected {FAKE_KEY}"},
        {"name": "ollama", "key": "gerekmez", "env": "", "model": "", "status": "off", "detail": "not running"},
    ])


def test_doctor_json_prints_valid_json_without_secrets(monkeypatch, capsys):
    monkeypatch.setenv("GROQ_API_KEY", FAKE_KEY)
    _fake_checks(monkeypatch)
    monkeypatch.setattr(cli, "load_config", lambda: make_config({"brain": ["a:m1"]}))
    assert cli.main(["doctor", "--json"]) == 0
    out = capsys.readouterr().out
    data = json.loads(out)
    assert FAKE_KEY not in out
    assert data["version"] == cli.package_version() and data["python"] and data["os"]
    assert data["checks"][1] == {"name": "Google search", "status": "fail", "detail": "401 for key ***",
                                 "fix": "alice connect google"}
    assert data["checks"][0]["detail"] == "3 notes in ~/.alice/memory"
    assert data["providers"][0] == {"name": "groq", "key": "set", "env": "GROQ_API_KEY", "model": "groq:m",
                                    "status": "fail", "detail": "rejected ***"}
    assert data["providers"][1]["key"] == "not needed"
    assert set(data["optional_packages"]) >= {"mss", "playwright", "pynput"}
    assert all(isinstance(v, bool) for v in data["optional_packages"].values())


def test_config_secrets_and_key_shapes_are_masked(monkeypatch):
    _fake_checks(monkeypatch, detail="tv tv-token-123456 and ghp_" + "b" * 30)
    cfg = make_config({"brain": ["a:m1"]})
    cfg.data["samsung_tv"]["token"] = "tv-token-123456"
    data = report(cfg, "1.0", probe=lambda c: [])
    assert data["checks"][1]["detail"] == "tv *** and ***"
    assert data["providers"] == [] and data["optional_packages"] == {}


def test_without_json_the_table_stays(monkeypatch, capsys):
    called = []
    monkeypatch.setattr(cli, "load_config", lambda: make_config({"brain": ["a:m1"]}))
    monkeypatch.setattr(cli, "doctor", lambda cfg: called.append(cfg) or 0)
    assert cli.main(["doctor"]) == 0 and len(called) == 1


def test_redact_walks_lists_and_keeps_other_types():
    out = redact({"a": ["x secret-value-1 y", 3, None], "b": True, "h": "C:\\Users\\me\\x"},
                 ["secret-value-1"], "C:\\Users\\me")
    assert out == {"a": ["x *** y", 3, None], "b": True, "h": "~\\x"}
    assert redact("/", [], "/") == "/"  # a home of "/" would turn every path into ~


def test_secret_values_skips_short_ones_and_survives_a_broken_provider_table(monkeypatch):
    monkeypatch.setenv("SOME_TOKEN", "1")
    monkeypatch.setenv("LONG_SECRET", "long-secret-value")
    cfg = make_config({"brain": ["a:m1"]})
    monkeypatch.setattr(type(cfg), "providers", lambda self: (_ for _ in ()).throw(RuntimeError("bad")))
    values = doctor.secret_values(cfg)
    assert "long-secret-value" in values and "1" not in values
