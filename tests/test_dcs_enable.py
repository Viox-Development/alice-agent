"""#1257: installing DCS (alice dcs install and Settings) turns on [sims] dcs, removing it turns it off."""

from __future__ import annotations

from typing import Any

from alice.config import load_config
from alice.sims import dcs


def _dcs_on() -> Any:
    return (load_config().data.get("sims", {}) or {}).get("dcs")


class System:
    def __init__(self):
        self.calls: list[str] = []

    def action(self, a, d):
        self.calls.append(a)
        return {"ok": True, "did": a}


def _panel(system=None):
    from alice.app.setup_panel import SetupPanel
    from tests.conftest import make_config

    return SetupPanel(make_config({"brain": ["a:m"], "fast": ["a:m"], "vision": ["a:m"]}), None, system)


def test_cli_install_turns_dcs_on_and_uninstall_turns_it_off(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("COLUMNS", "500")
    monkeypatch.setattr(dcs, "saved_games_dirs", lambda: [tmp_path])
    monkeypatch.setattr(dcs, "_core_running", lambda: False)
    assert _dcs_on() is False  # the default
    assert dcs.dcs_cmd(["install"]) == 0
    out = capsys.readouterr().out
    assert _dcs_on() is True and "DCS turned on: [sims] dcs = true" in out and "already running" not in out
    assert dcs.dcs_cmd(["install"]) == 0  # already on: nothing to say about it
    assert "DCS turned on:" not in capsys.readouterr().out
    assert dcs.dcs_cmd(["uninstall"]) == 0
    assert _dcs_on() is False and "DCS turned off: [sims] dcs = false" in capsys.readouterr().out


def test_cli_install_tells_how_to_restart_a_running_core(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("COLUMNS", "500")
    monkeypatch.setattr(dcs, "saved_games_dirs", lambda: [tmp_path])
    monkeypatch.setattr(dcs, "_core_running", lambda: True)
    assert dcs.dcs_cmd(["install"]) == 0
    assert "The core is already running" in capsys.readouterr().out


def test_panel_install_turns_dcs_on_and_restarts_a_running_core(tmp_path, monkeypatch):
    from alice.core import service

    monkeypatch.setattr(dcs, "saved_games_dirs", lambda: [tmp_path])
    monkeypatch.setattr(service, "read_state", lambda: {"running": True})
    p = _panel(System())
    assert p.action("dcs_install", {"on": True}) == {"ok": True, "count": 1, "enabled": True}
    assert _dcs_on() is True and p.cfg.data["sims"]["dcs"] is True and p.system.calls == ["restart"]
    assert (tmp_path / "Scripts" / "alice_export.lua").exists()
    assert p.action("dcs_install", {"on": True})["enabled"] is True
    assert p.system.calls == ["restart"]  # no change, no second restart
    assert p.action("dcs_install", {"on": False}) == {"ok": True, "count": 1, "enabled": False}
    assert _dcs_on() is False and p.system.calls == ["restart", "restart"]


def test_dcs_install_uses_the_configured_export_and_wingmen_settings(tmp_path, monkeypatch):
    monkeypatch.setattr(dcs, "saved_games_dirs", lambda: [tmp_path])
    p = _panel()
    p.cfg.data["sims"] = {"dcs_port": 45000, "dcs_wingmen_port": 45001, "dcs_wingmen": ["Uzi 2"]}

    assert p.action("dcs_install", {"on": True})["ok"]
    export = (tmp_path / "Scripts" / "alice_export.lua").read_text(encoding="utf-8")
    hook = (tmp_path / "Scripts" / "Hooks" / dcs.HOOK.name).read_text(encoding="utf-8")
    assert '"127.0.0.1", 45000,' in export
    assert "local ALICE_PORT = 45001" in hook and '"Uzi 2"' in hook


def test_cli_install_uses_the_configured_export_port(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import alice.config as config

    got = {}
    monkeypatch.setattr(dcs, "saved_games_dirs", lambda: [tmp_path])
    monkeypatch.setattr(config, "load_config", lambda: SimpleNamespace(data={"sims": {"dcs_port": 45000}}))
    monkeypatch.setattr(dcs, "set_enabled", lambda on: False)
    monkeypatch.setattr(dcs, "install", lambda dirs, **kw: got.update(kw) or dirs)

    assert dcs.dcs_cmd(["install"]) == 0
    assert got["port"] == 45000


def test_panel_install_with_the_core_stopped_only_writes_the_setting(tmp_path, monkeypatch):
    from alice.core import service

    monkeypatch.setattr(dcs, "saved_games_dirs", lambda: [tmp_path])
    monkeypatch.setattr(service, "read_state", lambda: {"running": False})
    p = _panel(System())
    assert p.action("dcs_install", {})["enabled"] is True
    assert _dcs_on() is True and p.system.calls == []


def test_panel_install_reports_a_failed_restart(tmp_path, monkeypatch):
    from alice.core import service

    class Broken(System):
        def action(self, a, d):
            return {"ok": False, "error": "no core"}

    monkeypatch.setattr(dcs, "saved_games_dirs", lambda: [tmp_path])
    monkeypatch.setattr(service, "read_state", lambda: {"running": True})
    assert _panel(Broken()).action("dcs_install", {"on": True}) == {"ok": False, "error": "no core"}
