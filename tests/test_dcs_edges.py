"""DCS: Lua escapes in mission files, the listener's quieter paths, and the alice dcs command. No DCS needed."""

from __future__ import annotations

import json
import os
import re
import socket
import sys
import time
import zipfile

import pytest

from alice.sims import dcs
from alice.sims.dcs import DCSListener, LuaError, parse_lua_table


# ------------------------------------------------------------------------------ Lua strings
def test_decimal_escapes_are_bytes_and_spell_utf8():
    t = parse_lua_table(r'{"a\000b", "g\195\182z", "1\0012", "\\195", "\q", "x\ny", "çöğ"}')
    assert t == {1: "a\x00b", 2: "göz", 3: "1\x012", 4: "\\195", 5: "q", 6: "x\ny", 7: "çöğ"}


def test_decimal_escape_in_a_mission_name(tmp_path):
    p = tmp_path / "m.miz"
    mission = r'''mission = { ["coalition"] = { ["blue"] = { ["country"] = { [1] = { ["plane"] = { ["group"] = {
        [1] = { ["name"] = "Ko\195\167", ["units"] = { [1] = { ["type"] = "F-16C_50", ["skill"] = "Player" } } } } } } } } } }'''
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("mission", mission)
    assert dcs.read_mission(p).group == "Koç"


def test_lua_odds_and_ends():
    src = """-- header
    x = { --[[ block
    comment ]] 0x1F, .5, 5., [[long]], [==[a]]b]==], 'single', [2.5] = false, ["k"] = 1e3; -7 }"""
    assert parse_lua_table(src) == {1: 31, 2: 0.5, 3: 5.0, 4: "long", 5: "a]]b", 6: "single", 2.5: False,
                                    "k": 1000.0, 7: -7}
    assert parse_lua_table("-- only a comment\n1") == 1
    assert parse_lua_table("x = { 1 } -- end") == {1: 1}


@pytest.mark.parametrize("bad, message", [
    ("", "unexpected end of input"),
    ("x = {", "unexpected end of input"),
    ("{ 1 ", "unexpected end of input"),
    ("x = @", "unexpected character '@'"),
    ("--[[ never closed", "unexpected end of input"),
])
def test_lua_rejects(bad, message):
    with pytest.raises(LuaError, match=message):
        parse_lua_table(bad)


# ------------------------------------------------------------------------------ mission file
def _miz(tmp_path, units, name="m.miz"):
    groups = ", ".join(
        f'[{i}] = {{ ["name"] = "G{i}", ["units"] = {{ [1] = {{ ["type"] = "{t}", ["skill"] = "{s}" }} }} }}'
        for i, (t, s) in enumerate(units, 1))
    text = ('mission = { ["coalition"] = { ["blue"] = { ["country"] = { [1] = { ["plane"] = { ["group"] = { '
            + groups + " } } } } } } }")
    p = tmp_path / name
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("mission", text)
    return p


def test_player_wins_over_an_earlier_client(tmp_path):
    m = dcs.read_mission(_miz(tmp_path, [("A-10C", "Client"), ("F-16C_50", "Player")]))
    assert (m.aircraft, m.group, m.waypoints) == ("F-16C_50", "G2", [])


def test_mission_without_a_player(tmp_path):
    with pytest.raises(ValueError, match="no player or client"):
        dcs.read_mission(_miz(tmp_path, [("A-10C", "High")]))


def test_latest_and_current_mission(tmp_path):
    (tmp_path / "Missions" / "sub").mkdir(parents=True)
    old = _miz(tmp_path / "Missions", [("A", "Player")], "old.miz")
    new = _miz(tmp_path / "Missions" / "sub", [("A", "Player")], "new.miz")
    os.utime(old, (1, 1))
    assert dcs.latest_mission([tmp_path]) == new
    assert dcs.latest_mission([tmp_path / "nowhere"]) is None
    assert dcs.current_mission([tmp_path]) == new             # no log: the newest mission
    (tmp_path / "Logs").mkdir()
    (tmp_path / "Logs" / "dcs.log").write_text("loadMission C:/gone.miz\n", encoding="utf-8")
    assert dcs.current_mission([tmp_path]) == new             # the logged file no longer exists


def test_saved_games_dirs_finds_stable_and_beta(tmp_path, monkeypatch):
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    assert dcs.saved_games_dirs() == []
    (tmp_path / "Saved Games" / "DCS.openbeta").mkdir(parents=True)
    (tmp_path / "Saved Games" / "DCS").mkdir()
    assert dcs.saved_games_dirs() == [tmp_path / "Saved Games" / "DCS", tmp_path / "Saved Games" / "DCS.openbeta"]


# ------------------------------------------------------------------------------ install
def test_uninstall_removes_scripts_left_without_the_export_line(tmp_path):
    dcs.install([tmp_path])
    (tmp_path / "Scripts" / "Export.lua").write_text("-- someone else's\n", encoding="utf-8")
    assert dcs.uninstall([tmp_path]) == [tmp_path]
    assert not (tmp_path / "Scripts" / "alice_export.lua").exists()
    assert (tmp_path / "Scripts" / "Export.lua").read_text(encoding="utf-8") == "-- someone else's\n"
    assert dcs.uninstall([tmp_path]) == []


def test_hook_escapes_wingman_names():
    hook = dcs.hook_lua(41300, ['Viper "1"', "a\\b", "  ", "x\ny"])
    assert "local ALICE_PORT = 41300" in hook
    assert 'local ALICE_NAMES = {"Viper \\"1\\"", "a\\\\b", "xy"}' in hook


# ------------------------------------------------------------------------------ data
def test_external_fuel_and_contacts():
    s = dcs.to_state({"aircraft": "F-16C_50", "fuel_int": 0.5, "fuel_ext": 0.25,
                      "rwr": "1|0.5|lock|SA-6;bad;2|x|search|EWR;3|-1.6|missile| "}, internal_fuel_kg=3000)
    assert s.fuel_kg == pytest.approx(2250) and s.extra["fuel_ext_kg"] == pytest.approx(750)
    assert [(c["id"], c["clock"], c["name"], c["lock"], c["missile"]) for c in s.extra["contacts"]] == [
        ("1", 1, "SA-6", True, False), ("3", 9, "?", False, True)]
    kg = dcs.to_state({"fuel_int": 2000, "fuel_ext": 900})
    assert kg.fuel_kg == 2900 and kg.extra["fuel_ext_kg"] == 900


@pytest.mark.parametrize("deg, clock", [(0, 12), (14, 12), (16, 1), (-30, 11), (180, 6), (359, 12)])
def test_clock_of(deg, clock):
    assert dcs.clock_of(deg) == clock


def test_listener_ends_a_silent_session_and_survives_a_bad_handler():
    ended = []

    def boom(_s):
        raise RuntimeError("companion broke")

    lis = DCSListener(boom, on_end=lambda: ended.append(1), port=0, timeout=0.0).start()
    tx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        tx.sendto(b"[1, 2]", ("127.0.0.1", lis.bound_port))       # not an object: skipped
        tx.sendto(json.dumps({"t": 1, "ias": 100}).encode(), ("127.0.0.1", lis.bound_port))
        deadline = time.monotonic() + 5
        while not ended and time.monotonic() < deadline:
            time.sleep(0.05)
    finally:
        tx.close()
        lis.stop()
    assert ended == [1] and lis.active is False                 # the packet that broke the handler didn't kill it


def test_listener_handles_without_a_socket():
    lis = DCSListener(lambda s: None)
    assert lis.bound_port == dcs.PORT
    lis.stop()
    lis._end()                                                  # not active: nothing to end


# ------------------------------------------------------------------------------ commands
def test_send_command_uses_the_command_port():
    rx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    rx.bind(("127.0.0.1", 0))
    rx.settimeout(2)
    data_port = rx.getsockname()[1] - dcs.COMMAND_OFFSET
    try:
        seq = dcs.send_command("cmd", "gear", port=data_port)
        assert rx.recv(100).decode() == f"{seq}|cmd|gear"
        assert dcs.send_command("freq", "251.000", port=data_port) == seq + 1
        assert rx.recv(100).decode() == f"{seq + 1}|freq|251.000"
    finally:
        rx.close()
    with pytest.raises(ValueError, match="command not allowed: eject"):
        dcs.send_command("cmd", "eject")


def test_default_command_port_differs_from_the_wingman_port():
    """Both sockets live in the one DCS process: on a shared port one of them silently gets nothing (#1256)."""
    from alice.config import default_config_dict
    from alice.sims import wingmen

    sims = default_config_dict()["sims"]
    assert dcs.command_port(sims["dcs_port"]) != sims["dcs_wingmen_port"]
    assert dcs.command_port() not in (dcs.WINGMEN_PORT, wingmen.PORT, dcs.PORT)
    # The installed script binds the same port send_command() sends to, for a custom data port too.
    lua = dcs._export_lua(5000)
    assert '"127.0.0.1", 5000,' in lua and "local CMD_PORT = PORT + 2" in lua and dcs.COMMAND_OFFSET == 2
    assert re.findall(r"setsockname\(([^)]*)\)", lua) == ['"127.0.0.1", CMD_PORT']


def test_dcs_cmd_install_status_and_kneeboard(tmp_path, monkeypatch, capsys):
    from alice import config
    from alice.sims import kneeboard

    monkeypatch.setenv("COLUMNS", "500")                       # rich wraps long tmp paths otherwise
    monkeypatch.setattr(dcs, "saved_games_dirs", lambda: [tmp_path])
    monkeypatch.setattr(config, "load_config", type("C", (), {"data": {"sims": {}}}))
    assert dcs.dcs_cmd(["status"]) == 0
    assert "not installed (alice dcs install)" in capsys.readouterr().out
    assert dcs.dcs_cmd(["install"]) == 0
    out = capsys.readouterr().out
    assert "alice_export.lua" in out and "(wingman commands)" in out
    (tmp_path / "Missions").mkdir()
    _miz(tmp_path / "Missions", [("F-16C_50", "Player")])
    assert dcs.dcs_cmd([]) == 0
    out = capsys.readouterr().out
    assert "installed" in out and "not installed" not in out and "last mission:" in out
    written = []
    monkeypatch.setattr(kneeboard, "write", lambda pages, dirs: written.append(dirs) or ["p1", "p2"])
    assert dcs.dcs_cmd(["kneeboard"]) == 0
    assert "2 pages written (m)" in capsys.readouterr().out and written
    assert dcs.dcs_cmd(["uninstall"]) == 0
    assert "removed:" in capsys.readouterr().out


def test_dcs_cmd_status_without_saved_games(monkeypatch, capsys):
    monkeypatch.setattr(dcs, "saved_games_dirs", lambda: [])
    assert dcs.dcs_cmd(["status"]) == 0
    assert "DCS Saved Games folder not found" in capsys.readouterr().out


def test_a_restarted_alice_does_not_take_an_old_confirmation_for_its_own_command():
    """DCS keeps sending the last "ack" while ALICE restarts: numbering from 1 again, the first new command matched it."""
    import importlib.util

    def started():
        spec = importlib.util.spec_from_file_location("dcs_fresh", dcs.__file__)
        mod = importlib.util.module_from_spec(spec)
        sys.modules["dcs_fresh"] = mod
        try:
            spec.loader.exec_module(mod)
        finally:
            del sys.modules["dcs_fresh"]
        return mod

    first, second = (started().send_command("cmd", "gear", port=9) for _ in range(2))
    assert first != second
