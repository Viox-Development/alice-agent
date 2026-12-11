"""anticipate: the paths test_anticipate.py doesn't reach (state errors, Steam edge cases, the WNF wrapper, QuietGame
edge cases, morning parsing and preparation)."""

from __future__ import annotations

import ctypes
import json
import sys
import types
from datetime import datetime

import pytest

from alice import anticipate as a

# conftest stubs these two for every test so nothing touches the real machine; keep the real ones to test them.
REAL_WNF = a._wnf
REAL_START_STEAM = a.start_steam_silent

# --- state ----------------------------------------------------------------------------------------------------------


def test_state_path_is_in_alice_home(monkeypatch, tmp_path):
    monkeypatch.setenv("ALICE_HOME", str(tmp_path))
    assert a.state_path() == tmp_path / "anticipate.json"


def test_load_state_ignores_a_non_dict(tmp_path):
    p = tmp_path / "s.json"
    p.write_text("[1, 2]", encoding="utf-8")
    assert a.load_state(p) == {}


def test_save_state_gives_up_after_five_permission_errors(monkeypatch, tmp_path):
    tries, sleeps = [], []

    def locked(src, dst):
        tries.append(src)
        raise PermissionError("locked")

    monkeypatch.setattr(a.os, "replace", locked)
    monkeypatch.setattr(a.time, "sleep", sleeps.append)
    p = tmp_path / "s.json"
    a.save_state({"x": 1}, p)
    assert len(tries) == 5 and sleeps == pytest.approx([0.05, 0.1, 0.15, 0.2])
    assert not p.exists() and not list(tmp_path.glob("*.tmp"))


def test_save_state_when_the_temp_file_cannot_be_removed(monkeypatch, tmp_path):
    def broken(src, dst):
        raise OSError("disk")

    def unlink(self, missing_ok=False):
        raise OSError("busy")

    monkeypatch.setattr(a.os, "replace", broken)
    monkeypatch.setattr(a.Path, "unlink", unlink)
    a.save_state({"x": 1}, tmp_path / "s.json")  # no exception


def test_state_edit_does_not_save_when_the_block_fails(tmp_path):
    p = tmp_path / "s.json"
    a.save_state({"keep": 1}, p)
    with pytest.raises(RuntimeError):
        with a.state_edit(p) as st:
            st["lost"] = True
            raise RuntimeError("stop")
    assert a.load_state(p) == {"keep": 1}


# --- Steam ----------------------------------------------------------------------------------------------------------


def test_steam_root_on_windows_without_steam(monkeypatch):
    def open_key(root, path):
        raise OSError("no key")

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setitem(sys.modules, "winreg", types.SimpleNamespace(HKEY_CURRENT_USER=0, OpenKey=open_key))
    assert a._steam_root() is None


def test_manifest_without_steam(monkeypatch):
    monkeypatch.setattr(a, "_steam_root", lambda: None)
    assert a.steam_manifest() is None


def write_manifest(lib, flags="4", auto="0", build="100", name="War Thunder"):
    (lib / "steamapps").mkdir(parents=True, exist_ok=True)
    (lib / "steamapps" / f"appmanifest_{a.WT_APPID}.acf").write_text(
        f'"AppState"\n{{\n\t"name"\t\t"{name}"\n\t"StateFlags"\t\t"{flags}"\n\t"buildid"\t\t"{build}"\n'
        f'\t"AutoUpdateBehavior"\t\t"{auto}"\n}}\n', encoding="utf-8")


def test_manifest_in_the_main_folder_without_a_library_list(tmp_path):
    write_manifest(tmp_path, flags="6")
    assert a.steam_manifest(root=tmp_path) == {"name": "War Thunder", "StateFlags": "6", "AutoUpdateBehavior": "0",
                                                "buildid": "100"}


def test_manifest_not_in_any_library(tmp_path):
    (tmp_path / "steamapps").mkdir()
    (tmp_path / "steamapps" / "libraryfolders.vdf").write_text('"0"\n{\n"path"\t"' + str(tmp_path / "lib2") + '"\n}\n',
                                                              encoding="utf-8")
    assert a.steam_manifest(root=tmp_path) is None


def test_manifest_with_missing_fields(tmp_path):
    (tmp_path / "steamapps").mkdir()
    (tmp_path / "steamapps" / f"appmanifest_{a.WT_APPID}.acf").write_text('"AppState" {}', encoding="utf-8")
    assert a.steam_manifest(root=tmp_path) == {"name": "", "StateFlags": "", "AutoUpdateBehavior": "", "buildid": ""}


def test_update_state_edge_cases():
    assert a.update_state(None) is None and a.update_state({}) is None
    assert a.update_state({"StateFlags": "abc"}) is None
    u = a.update_state({"StateFlags": ""})
    assert u == {"pending": False, "downloading": False, "on_launch_only": False, "build": "", "name": "the game"}
    assert a.update_state({"StateFlags": str(2 | 1024)})["pending"] is False


def test_steam_running_names():
    assert a.steam_running({"Steam.exe", "x"}) and a.steam_running({"steam_osx"})
    assert not a.steam_running({"steamwebhelper"})


def test_prep_says_when_the_update_is_downloading():
    out = a.prep_game_update(set(), lambda t, b: None, {}, manifest={"StateFlags": "1026", "name": "WT"})
    assert out == "the WT update is downloading in Steam."


def test_prep_with_nothing_pending():
    assert a.prep_game_update(set(), lambda t, b: None, {}, manifest={"StateFlags": "4"}) == ""


def test_prep_when_steam_is_already_running():
    started = []
    out = a.prep_game_update({"steam.exe"}, lambda t, b: None, {}, manifest={"StateFlags": "6", "name": "WT"},
                             start=lambda: started.append(1) or True)
    assert out == "the WT update is waiting in Steam." and started == []


def test_prep_when_steam_cannot_be_started():
    out = a.prep_game_update(set(), lambda t, b: None, {}, manifest={"StateFlags": "6", "name": "WT"},
                             start=lambda: False)
    assert out == "the WT update is waiting in Steam."


def test_prep_tells_the_setting_again_for_a_new_build():
    told = []
    st = {"update_told": "100"}
    m = {"StateFlags": "6", "AutoUpdateBehavior": "1", "buildid": "100", "name": "WT"}
    a.prep_game_update(set(), lambda t, b: told.append(t), st, manifest=m)
    assert told == []
    a.prep_game_update(set(), lambda t, b: told.append(t), st, manifest={**m, "buildid": "101"})
    assert len(told) == 1 and st["update_told"] == "101"


def test_prep_reads_the_manifest_itself(monkeypatch):
    monkeypatch.setattr(a, "steam_manifest", lambda: None)
    assert a.prep_game_update(set(), lambda t, b: None, {}) == ""


def test_start_steam_on_windows_popen_error(monkeypatch, tmp_path):
    (tmp_path / "steam.exe").write_text("", encoding="utf-8")

    def popen(*args, **kw):
        raise OSError("blocked")

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(a.subprocess, "Popen", popen)
    assert REAL_START_STEAM(tmp_path) is False


def test_start_steam_on_windows_without_a_steam_folder(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(a, "_steam_root", lambda: None)
    assert REAL_START_STEAM() is False


def test_start_steam_on_windows_uses_detached_flags(monkeypatch, tmp_path):
    (tmp_path / "steam.exe").write_text("", encoding="utf-8")
    seen = []
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(a.subprocess, "DETACHED_PROCESS", 8, raising=False)
    monkeypatch.setattr(a.subprocess, "CREATE_NEW_PROCESS_GROUP", 512, raising=False)
    monkeypatch.setattr(a.subprocess, "Popen", lambda cmd, **kw: seen.append((cmd, kw)))
    assert REAL_START_STEAM(tmp_path) is True
    assert seen[0][0] == [str(tmp_path / "steam.exe"), "-silent"] and seen[0][1]["creationflags"] == 8 | 512


# --- WNF (Do Not Disturb) -------------------------------------------------------------------------------------------


def test_wnf_is_windows_only(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    assert REAL_WNF() is None


class FakeNtdll:
    """Stores the WNF value like Windows would; the args are ctypes byref() objects."""

    def __init__(self, value=0, query_status=0, update_status=0, size=4):
        self.value, self.query_status, self.update_status, self.size = value, query_status, update_status, size
        self.names = []

    def NtQueryWnfStateData(self, name, type_id, scope, stamp, buf, size):  # noqa: N802
        self.names.append(name._obj.value)
        buf._obj.value = self.value
        size._obj.value = self.size
        return self.query_status

    def NtUpdateWnfStateData(self, name, buf, length, *rest):  # noqa: N802
        assert length == 4
        if self.update_status == 0:
            self.value = buf._obj.value
        return self.update_status


@pytest.fixture
def ntdll(monkeypatch):
    def make(**kw):
        nt = FakeNtdll(**kw)
        monkeypatch.setattr(sys, "platform", "win32")
        monkeypatch.setattr(ctypes, "windll", types.SimpleNamespace(ntdll=nt), raising=False)
        return nt

    return make


def test_wnf_reads_and_writes_the_quiet_hours_state(ntdll):
    nt = ntdll(value=0)
    read, write = REAL_WNF()
    assert read() == 0 and nt.names[0] == a.DND_STATE
    assert write(a.DND_ALARMS_ONLY) is True and nt.value == a.DND_ALARMS_ONLY and read() == a.DND_ALARMS_ONLY


def test_wnf_read_failure(ntdll):
    ntdll(query_status=1)
    read, _write = REAL_WNF()
    assert read() is None


def test_wnf_read_with_an_unexpected_size(ntdll):
    ntdll(size=8)
    read, _write = REAL_WNF()
    assert read() is None


def test_wnf_write_failure(ntdll):
    nt = ntdll(value=0, update_status=5)
    _read, write = REAL_WNF()
    assert write(2) is False and nt.value == 0


def test_quiet_game_uses_wnf_only_when_enabled(monkeypatch):
    monkeypatch.setattr(a, "_wnf", lambda: ("r", "w"))
    assert a.QuietGame(enabled=True).wnf == ("r", "w")
    assert a.QuietGame(enabled=False).wnf is None


# --- QuietGame edge cases -------------------------------------------------------------------------------------------


def fake_wnf(value=0, writable=True):
    box = {"v": value, "writes": []}

    def read():
        return box["v"]

    def write(v):
        box["writes"].append(v)
        if writable:
            box["v"] = v
        return writable

    return box, (read, write)


def test_disabled_quiet_game_does_nothing(tmp_path):
    box, wnf = fake_wnf()
    assert a.QuietGame(enabled=False, wnf=wnf, path=tmp_path / "s.json").mode("flight") == ""
    assert box["writes"] == []


def test_without_wnf_nothing_happens(tmp_path, monkeypatch):
    monkeypatch.setattr(a, "_wnf", lambda: None)
    assert a.QuietGame(path=tmp_path / "s.json").mode("flight") == ""


def test_flight_when_dnd_cannot_be_turned_on(tmp_path):
    p = tmp_path / "s.json"
    box, wnf = fake_wnf(writable=False)
    assert a.QuietGame(wnf=wnf, path=p).mode("flight") == ""
    assert "dnd_prev" not in a.load_state(p)


def test_flight_when_state_is_unreadable_or_already_on(tmp_path):
    p = tmp_path / "s.json"
    _box, wnf = fake_wnf(value=None)
    assert a.QuietGame(wnf=wnf, path=p).mode("flight") == ""
    _box, wnf = fake_wnf(value=1)
    assert a.QuietGame(wnf=wnf, path=p).mode("flight") == ""


def test_a_broken_saved_previous_value_restores_to_off(tmp_path):
    p = tmp_path / "s.json"
    a.save_state({"dnd_prev": "abc"}, p)
    box, wnf = fake_wnf(value=a.DND_ALARMS_ONLY)
    assert a.QuietGame(wnf=wnf, path=p).mode("menu") == a._("Do not disturb restored")
    assert box["v"] == 0 and "dnd_prev" not in a.load_state(p)


def test_leaving_flight_without_a_note_does_nothing(tmp_path):
    box, wnf = fake_wnf(value=a.DND_ALARMS_ONLY)
    assert a.QuietGame(wnf=wnf, path=tmp_path / "s.json").mode("menu") == ""
    assert box["writes"] == []


# --- morning --------------------------------------------------------------------------------------------------------


def test_morning_habits_skip_empty_and_unmatched_lines():
    lines = ["garbage", "2026-11-02 07:10:00 voice heard:   ", "2026-11-02 07:20:00 voice heard: hava nasıl",
             "2026-11-02 04:00:00 voice heard: program"]
    topics, starts = a.morning_habits(lines)
    assert topics == {"hava": 1} and starts == [7 * 60 + 20]


def test_morning_habits_old_log_format_and_answer_part():
    topics, _starts = a.morning_habits(["2026-11-02 08:00:00 x duyulan [tr]: e-posta var mı | cevap: yok"])
    assert topics == {"posta": 1}


def test_read_log_tail_missing_file(tmp_path):
    assert a._read_log_tail(tmp_path / "nope.log") == []


def test_read_log_tail_keeps_only_the_end(tmp_path):
    p = tmp_path / "v.log"
    p.write_text("one\ntwo\nthree\n", encoding="utf-8")
    assert a._read_log_tail(p, max_bytes=6) == ["three"]


def test_session_lines_skip_bad_files(tmp_path):
    (tmp_path / "notes.json").write_text("{}", encoding="utf-8")
    (tmp_path / "20261102-070000.json").write_text("not json", encoding="utf-8")
    (tmp_path / "20261103-070000.json").write_text("[]", encoding="utf-8")
    (tmp_path / "20261104-070000.json").write_text(json.dumps({"messages": [
        {"role": "assistant", "content": "hi"}, {"role": "user", "content": [{"type": "image"}]}]}), encoding="utf-8")
    (tmp_path / "20261105-070000.json").write_text(json.dumps({"messages": [
        {"role": "user", "content": "  bugün   ne var  "}]}), encoding="utf-8")
    assert a.session_lines(tmp_path) == ["2026-11-05 07:00:00 chat heard: bugün ne var"]


def test_session_lines_default_folder(monkeypatch, tmp_path):
    monkeypatch.setenv("ALICE_HOME", str(tmp_path))
    (tmp_path / "sessions").mkdir()
    assert a.session_lines() == []


def day_lines(n, text, hour=7, minute=30):
    return [f"2026-11-{d:02d} {hour:02d}:{minute:02d}:00 voice heard: {text}" for d in range(1, n + 1)]


def test_morning_plan_needs_enough_days_and_a_habit():
    assert a.morning_plan(day_lines(2, "hava")) == ([], None)
    assert a.morning_plan(day_lines(5, "selam")) == ([], None)
    assert a.morning_plan(day_lines(4, "hava")) == (["hava"], 7 * 60 + 30 - 20)


def test_morning_plan_never_before_five():
    assert a.morning_plan(day_lines(3, "hava", hour=5, minute=10))[1] == 5 * 60


def test_prepare_morning_skips_unknown_failing_and_empty_topics():
    def boom():
        raise RuntimeError("down")

    fetch = {"hava": lambda: "  güneşli \n 12 derece ", "program": boom, "posta": lambda: None,
             "oyun": lambda: "x" * 500}
    out = a.prepare_morning(None, ["hava", "program", "posta", "oyun", "bilinmeyen"], datetime(2026, 11, 2, 7), fetch)
    assert out == {"hava": "güneşli 12 derece", "oyun": "x" * 300}


def test_prepare_morning_uses_the_real_fetchers(monkeypatch):
    monkeypatch.setattr(a, "_fetchers", lambda cfg, now: {"hava": lambda: "ok"})
    assert a.prepare_morning(None, ["hava"], datetime(2026, 11, 2, 7)) == {"hava": "ok"}


def test_program_fetcher_uses_the_brief(monkeypatch):
    from alice.extras import brief

    seen = {}

    def gather(b, now, weather_fn):
        seen.update(b=b, now=now, weather=weather_fn("x"))
        return {"today": "10:00 ders"}

    monkeypatch.setattr(brief, "gather", gather)
    monkeypatch.setattr(brief, "weather", lambda city, auto: f"hava {city} {auto}")
    cfg = types.SimpleNamespace(data={"brief": {"city": "Ankara"}})
    now = datetime(2026, 11, 2, 7)
    f = a._fetchers(cfg, now)
    assert f["program"]() == "10:00 ders" and seen == {"b": {"city": "Ankara"}, "now": now, "weather": ""}
    assert f["hava"]() == "hava Ankara True"


def test_ready_line_is_empty_without_answers(tmp_path):
    p = tmp_path / "s.json"
    assert a.ready_line(datetime(2026, 11, 2, 8), p) == ""
    a.save_state({"morning": {"day": "2026-11-02", "answers": {}}}, p)
    assert a.ready_line(datetime(2026, 11, 2, 8), p) == ""


def test_morning_check_waits_until_the_planned_time(tmp_path):
    log = tmp_path / "voice.log"
    log.write_text("\n".join(day_lines(4, "hava")) + "\n", encoding="utf-8")
    m = a.Morning(None, log=log, path=tmp_path / "s.json", fetch={"hava": lambda: "güneşli"})
    assert m.check(datetime(2026, 11, 20, 6, 0)) is None  # before 07:10
    assert m.check(datetime(2026, 11, 20, 7, 15)) == {"hava": "güneşli"}
    assert m.check(datetime(2026, 11, 20, 7, 30)) is None  # once a day


def test_morning_check_without_a_plan(tmp_path):
    m = a.Morning(None, log=tmp_path / "voice.log", path=tmp_path / "s.json", fetch={})
    assert m.check(datetime(2026, 11, 20, 8)) is None


def test_morning_check_after_noon(tmp_path):
    log = tmp_path / "voice.log"
    log.write_text("\n".join(day_lines(4, "hava")) + "\n", encoding="utf-8")
    m = a.Morning(None, log=log, path=tmp_path / "s.json", fetch={"hava": lambda: "x"})
    assert m.check(datetime(2026, 11, 20, 12, 5)) is None

