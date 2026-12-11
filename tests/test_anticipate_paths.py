"""anticipate: state file, Steam, Do Not Disturb and the morning plan, on the paths the main test doesn't take."""

from __future__ import annotations

import ctypes
import json
import sys
from datetime import datetime
from types import SimpleNamespace
from typing import Any

import pytest

from alice import anticipate as a

# conftest replaces these two for every test; keep the real ones to test them with fakes underneath.
_REAL_WNF = a._wnf
_REAL_START_STEAM = a.start_steam_silent


# ---------------------------------------------------------------------------------- state file
def test_load_state_of_a_non_object_is_empty(tmp_path):
    p = tmp_path / "s.json"
    p.write_text("[1, 2]", encoding="utf-8")
    assert a.load_state(p) == {}


def test_load_state_uses_the_home_folder(monkeypatch, tmp_path):
    monkeypatch.setattr(a, "alice_home", lambda: tmp_path)
    (tmp_path / "anticipate.json").write_text('{"x": 1}', encoding="utf-8")
    assert a.state_path() == tmp_path / "anticipate.json" and a.load_state() == {"x": 1}


def test_a_file_that_stays_locked_is_given_up_after_five_tries(monkeypatch, tmp_path):
    tries, sleeps = [], []

    def locked(src, dst):
        tries.append(src)
        raise PermissionError("locked")

    monkeypatch.setattr(a.os, "replace", locked)
    monkeypatch.setattr(a.time, "sleep", sleeps.append)
    a.save_state({"x": 1}, tmp_path / "s.json")
    assert len(tries) == 5 and sleeps == pytest.approx([0.05, 0.1, 0.15, 0.2])
    assert not (tmp_path / "s.json").exists() and not list(tmp_path.glob("*.tmp"))


def test_a_temp_file_that_cannot_be_removed_is_left(monkeypatch, tmp_path):
    def broken(src, dst):
        raise OSError("disk full")

    monkeypatch.setattr(a.os, "replace", broken)
    monkeypatch.setattr(a.Path, "unlink", lambda self, missing_ok=False: (_ for _ in ()).throw(OSError("busy")))
    a.save_state({"x": 1}, tmp_path / "s.json")  # no exception


def test_state_edit_writes_what_the_block_changed(tmp_path):
    p = tmp_path / "s.json"
    with a.state_edit(p) as st:
        st["k"] = "v"
    assert a.load_state(p) == {"k": "v"}


def test_state_edit_writes_nothing_when_the_block_fails(tmp_path):
    p = tmp_path / "s.json"
    with pytest.raises(RuntimeError), a.state_edit(p) as st:
        st["k"] = "v"
        raise RuntimeError("stop")
    assert not p.exists()


# ---------------------------------------------------------------------------------------- Steam
def test_windows_without_steam_in_the_registry(monkeypatch):
    class NoKey:
        HKEY_CURRENT_USER = object()

        def OpenKey(self, root, path):
            raise FileNotFoundError(path)

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setitem(sys.modules, "winreg", NoKey())
    assert a._steam_root() is None


def test_manifest_without_steam(monkeypatch):
    monkeypatch.setattr(a, "_steam_root", lambda: None)
    assert a.steam_manifest() is None


def test_manifest_in_the_main_folder_without_a_library_list(tmp_path):
    (tmp_path / "steamapps").mkdir()
    (tmp_path / "steamapps" / f"appmanifest_{a.WT_APPID}.acf").write_text(
        '"AppState" { "name" "War Thunder" "StateFlags" "4" }', encoding="utf-8")
    assert a.steam_manifest(root=tmp_path) == {"name": "War Thunder", "StateFlags": "4", "AutoUpdateBehavior": "",
                                               "buildid": ""}


def test_manifest_not_installed(tmp_path):
    (tmp_path / "steamapps").mkdir()
    assert a.steam_manifest(root=tmp_path) is None


@pytest.mark.parametrize("manifest", [None, {}, {"StateFlags": "lots"}])
def test_update_state_of_nothing_or_bad_flags(manifest):
    assert a.update_state(manifest) is None


def test_update_state_defaults():
    u = a.update_state({"StateFlags": "1026"})
    assert u == {"pending": False, "downloading": True, "on_launch_only": False, "build": "", "name": "the game"}


def test_steam_running_ignores_case():
    assert a.steam_running({"Steam.EXE"}) and a.steam_running({"steam_osx"}) and not a.steam_running({"steamwebhelper"})


def test_prep_reports_a_download_in_progress():
    m = {"name": "War Thunder", "StateFlags": "1030"}
    assert a.prep_game_update(set(), lambda t, b: None, {}, manifest=m) == "the War Thunder update is downloading in Steam."


def test_prep_says_the_update_waits_when_steam_does_not_start():
    m = {"name": "War Thunder", "StateFlags": "6", "AutoUpdateBehavior": "0"}
    assert a.prep_game_update(set(), lambda t, b: None, {}, manifest=m, start=lambda: False) == \
        "the War Thunder update is waiting in Steam."


def test_prep_reads_the_real_manifest_when_none_is_given(monkeypatch):
    monkeypatch.setattr(a, "steam_manifest", lambda: None)
    assert a.prep_game_update(set(), lambda t, b: None, {}) == ""


def test_windows_steam_that_cannot_start(monkeypatch, tmp_path):
    (tmp_path / "steam.exe").write_text("x", encoding="utf-8")
    monkeypatch.setattr(sys, "platform", "win32")

    def fail(*args, **kw):
        raise OSError("blocked")

    monkeypatch.setattr(a.subprocess, "Popen", fail)
    assert _REAL_START_STEAM(tmp_path) is False


def test_windows_steam_folder_without_the_exe(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "win32")
    assert _REAL_START_STEAM(tmp_path) is False


# ----------------------------------------------------------------------------- do not disturb
def test_wnf_is_windows_only(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    assert _REAL_WNF() is None


class FakeNtdll:
    """NtQueryWnfStateData / NtUpdateWnfStateData over one stored value."""

    def __init__(self, value: int, query_status: int = 0, size: int = 4, update_status: int = 0, sticky: bool = False):
        self.value, self.query_status, self.size = value, query_status, size
        self.update_status, self.sticky = update_status, sticky

    def NtQueryWnfStateData(self, name, type_id, scope, stamp, buf, size):  # noqa: N802 - the Windows name
        assert name._obj.value == a.DND_STATE
        buf._obj.value, size._obj.value = self.value, self.size
        return self.query_status

    def NtUpdateWnfStateData(self, name, buf, length, *rest):  # noqa: N802 - the Windows name
        if not self.sticky:
            self.value = buf._obj.value
        return self.update_status


def fake_windows(monkeypatch, nt: FakeNtdll):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(ntdll=nt), raising=False)
    wnf = _REAL_WNF()
    assert wnf is not None
    return wnf


def test_wnf_reads_and_writes_the_quiet_hours_state(monkeypatch):
    nt = FakeNtdll(0)
    read, write = fake_windows(monkeypatch, nt)
    assert read() == 0
    wrote = write(a.DND_ALARMS_ONLY)
    after = read()
    assert wrote is True and nt.value == a.DND_ALARMS_ONLY and after == 2


@pytest.mark.parametrize("nt", [FakeNtdll(0, query_status=1), FakeNtdll(0, size=8)])
def test_wnf_read_failures_are_none(monkeypatch, nt):
    read, _write = fake_windows(monkeypatch, nt)
    assert read() is None


@pytest.mark.parametrize("nt", [FakeNtdll(0, update_status=5), FakeNtdll(0, sticky=True)])
def test_wnf_write_that_did_not_stick_is_false(monkeypatch, nt):
    _read, write = fake_windows(monkeypatch, nt)
    wrote = write(a.DND_ALARMS_ONLY)
    assert wrote is False


def test_quiet_game_switched_off_does_nothing(tmp_path):
    q = a.QuietGame(enabled=False, path=tmp_path / "s.json")
    assert q.wnf is None and q.mode("flight") == ""


def test_quiet_game_without_wnf_does_nothing(tmp_path):
    assert a.QuietGame(path=tmp_path / "s.json").mode("flight") == ""  # conftest: no Windows state


def test_quiet_game_unreadable_state_is_left_alone(tmp_path):
    q = a.QuietGame(wnf=(lambda: None, lambda v: pytest.fail("must not write")), path=tmp_path / "s.json")
    assert q.mode("flight") == ""


def test_quiet_game_failed_write_leaves_no_note(tmp_path):
    q = a.QuietGame(wnf=(lambda: 0, lambda v: False), path=tmp_path / "s.json")
    assert q.mode("flight") == "" and "dnd_prev" not in a.load_state(tmp_path / "s.json")


def test_quiet_game_restores_off_when_the_note_is_broken(tmp_path):
    p = tmp_path / "s.json"
    a.save_state({"dnd_prev": "junk"}, p)
    state = {"v": a.DND_ALARMS_ONLY}
    q = a.QuietGame(wnf=(lambda: state["v"], lambda v: state.update(v=v) or True), path=p)
    assert q.mode("normal") == "Do not disturb restored" and state["v"] == 0
    assert "dnd_prev" not in a.load_state(p)


def test_quiet_game_without_a_note_leaves_the_mode_alone(tmp_path):
    q = a.QuietGame(wnf=(lambda: a.DND_ALARMS_ONLY, lambda v: pytest.fail("must not write")), path=tmp_path / "s.json")
    assert q.mode("normal") == ""


# ------------------------------------------------------------------------------------- morning
def line(day: int, hm: str, text: str) -> str:
    return f"2026-10-{day:02d} {hm}:00 live heard [gemini]: {text} | answer: ..."


def test_lines_with_nothing_heard_are_skipped():
    topics, starts = a.morning_habits([line(1, "07:00", " "), "garbage", line(1, "07:05", "weather today")])
    assert topics == {"hava": 1} and starts == [7 * 60 + 5]


def test_first_questions_on_no_known_topic_count_as_days_only():
    topics, starts = a.morning_habits([line(d, "07:00", "tell me a joke") for d in (1, 2, 3)])
    assert not topics and len(starts) == 3


def test_morning_plan_needs_enough_days():
    assert a.morning_plan([line(d, "07:00", "weather") for d in (1, 2)]) == ([], None)


def test_morning_plan_needs_a_topic_asked_often_enough():
    lines = [line(1, "07:00", "weather"), line(2, "07:00", "calendar"), line(3, "07:00", "emails")]
    assert a.morning_plan(lines) == ([], None)


def test_morning_plan_never_starts_before_five():
    lines = [line(d, "05:05", "weather") for d in (1, 2, 3)]
    assert a.morning_plan(lines) == (["hava"], 5 * 60)


def test_log_tail_of_a_missing_file_is_empty(tmp_path):
    assert a._read_log_tail(tmp_path / "nope.log") == []


def test_log_tail_keeps_only_the_end(tmp_path):
    p = tmp_path / "voice.log"
    p.write_bytes(b"first\nsecond\nthird\n")  # bytes, so Windows newlines do not change the tail size
    assert a._read_log_tail(p, max_bytes=6) == ["third"]


def test_session_lines_skip_bad_names_and_bad_files(tmp_path):
    (tmp_path / "notes.json").write_text('{"messages": [{"role": "user", "content": "x"}]}', encoding="utf-8")
    (tmp_path / "20261003-071500.json").write_text("[1, 2]", encoding="utf-8")  # not an object
    (tmp_path / "20261004-071500.json").write_text(json.dumps({"messages": [
        {"role": "assistant", "content": "hi"}, {"role": "user", "content": [{"type": "image"}]}]}), encoding="utf-8")
    (tmp_path / "20261005-071500.json").write_text(json.dumps({"messages": [
        {"role": "user", "content": "what's   the\nweather"}]}), encoding="utf-8")
    assert a.session_lines(tmp_path) == ["2026-10-05 07:15:00 chat heard: what's the weather"]


def test_session_lines_default_folder_and_limit(monkeypatch, tmp_path):
    monkeypatch.setattr(a, "alice_home", lambda: tmp_path)
    (tmp_path / "sessions").mkdir()
    for d in (1, 2, 3):
        (tmp_path / "sessions" / f"202610{d:02d}-070000.json").write_text(
            json.dumps({"messages": [{"role": "user", "content": f"q{d}"}]}), encoding="utf-8")
    assert [ln[-2:] for ln in a.session_lines(limit=2)] == ["q2", "q3"]  # the newest two


def test_prepare_morning_skips_unknown_broken_and_empty_topics():
    def boom():
        raise RuntimeError("offline")

    fetch: dict[str, Any] = {"hava": boom, "program": lambda: "  ", "posta": lambda: "x " * 400, "oyun": lambda: None}
    out = a.prepare_morning(None, ["hava", "program", "posta", "oyun", "other"], datetime(2026, 10, 7, 7), fetch)
    assert list(out) == ["posta"] and len(out["posta"]) == 300


def test_prepare_morning_builds_the_fetchers_itself(monkeypatch):
    monkeypatch.setattr(a, "_fetchers", lambda cfg, now: {"hava": lambda: "sunny"})
    assert a.prepare_morning(None, ["hava"], datetime(2026, 10, 7, 7)) == {"hava": "sunny"}


def test_program_and_weather_fetchers(monkeypatch):
    from alice.extras import brief

    seen: dict[str, Any] = {}

    def gather(b, now=None, weather_fn: Any = None):
        seen.update(b=b, now=now, weather=weather_fn("x"))
        return {"today": "lesson at 9"}

    monkeypatch.setattr(brief, "gather", gather)
    monkeypatch.setattr(brief, "weather", lambda city, auto=False: f"{city or '?'} 14C auto={auto}")
    now = datetime(2026, 10, 7, 7)
    f = a._fetchers(SimpleNamespace(data={"brief": {"city": "Ankara"}}), now)
    assert f["program"]() == "lesson at 9" and seen == {"b": {"city": "Ankara"}, "now": now, "weather": ""}
    assert f["hava"]() == "Ankara 14C auto=True"
    assert a._fetchers(None, now)["hava"]() == "? 14C auto=True"  # no config: no city


def test_ready_line_with_nothing_prepared(tmp_path):
    assert a.ready_line(datetime(2026, 10, 7, 8), tmp_path / "s.json") == ""


def test_ready_line_reads_the_state_file_by_default(monkeypatch, tmp_path):
    monkeypatch.setattr(a, "state_path", lambda: tmp_path / "s.json")
    a.save_state({"morning": {"day": f"{datetime.now():%Y-%m-%d}", "answers": {"hava": "sunny"}}}, tmp_path / "s.json")
    expected = "hava: sunny" if datetime.now().hour < a.READY_UNTIL else ""
    assert a.ready_line(path=None) == expected


def test_morning_check_outside_the_window_or_without_a_plan(tmp_path):
    (tmp_path / "voice.log").write_text("", encoding="utf-8")
    m = a.Morning(cfg=None, log=tmp_path / "voice.log", path=tmp_path / "s.json", fetch={})
    assert m.check(datetime(2026, 10, 7, 7)) is None  # no history: no plan
    lines = [line(d, "07:00", "weather") for d in (1, 2, 3)]
    (tmp_path / "voice.log").write_text("\n".join(lines), encoding="utf-8")
    assert m.check(datetime(2026, 10, 8, 12, 30)) is None  # after noon
    m2 = a.Morning(cfg=None, log=tmp_path / "voice.log", path=tmp_path / "s.json", fetch={"hava": lambda: "sunny"})
    assert m2.check(datetime(2026, 10, 9, 6, 45)) == {"hava": "sunny"}
    assert a.load_state(tmp_path / "s.json")["morning"]["day"] == "2026-10-09"


def test_morning_reads_typed_chats_next_to_the_voice_log(tmp_path):
    (tmp_path / "voice.log").write_text("", encoding="utf-8")
    (tmp_path / "sessions").mkdir()
    for d in (1, 2, 3):
        (tmp_path / "sessions" / f"202610{d:02d}-070000.json").write_text(
            json.dumps({"messages": [{"role": "user", "content": "what's on my calendar"}]}), encoding="utf-8")
    m = a.Morning(cfg=None, log=tmp_path / "voice.log", path=tmp_path / "s.json", fetch={"program": lambda: "lesson"})
    assert m.check(datetime(2026, 10, 4, 6, 50)) == {"program": "lesson"}
