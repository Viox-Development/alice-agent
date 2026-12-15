"""The console window watcher names the program behind each window and whether ALICE started it (#1073)."""

from __future__ import annotations

import sys

import pytest

from alice import consolewatch as cw
from alice.consolewatch import Proc

T = 1_000.0


def table(*procs: Proc) -> dict[int, Proc]:
    return {p.pid: p for p in procs}


CORE = Proc(10, 4, "pythonw.exe", r"C:\a\.venv\Scripts\pythonw.exe -m alice core run --tray", T - 500)
EXPLORER = Proc(4, 1, "explorer.exe", r"C:\Windows\explorer.exe", T - 900)
PWSH = Proc(20, 10, "pwsh.exe", "pwsh.EXE -NoProfile -NonInteractive -Command gh pr list", T - 2)
GH = Proc(30, 20, "gh.exe", "gh pr list", T - 1)
CONHOST = Proc(21, 10, "conhost.exe", r"\??\C:\Windows\system32\conhost.exe 0xffffffff -ForceV1", T - 2)
ASUS = Proc(40, 3, "asus_framework.exe", "asus_framework.exe", T - 800)
ASUS_PS = Proc(41, 40, "powershell.exe", "powershell.exe -Command Get-Thing", T - 0.5)


@pytest.mark.parametrize(("cmd", "want"), [
    (r"C:\x\pythonw.exe -m alice core run --tray", True),
    (r'"C:\x\python.exe" -m alice.voice.tts_server --port 1', True),
    (r"C:\x\Scripts\alice.exe app", True),
    (r"C:\x\python.exe C:\x\site-packages\alice\__main__.py", True),
    (r"C:\x\python.exe -m malice", False),
    (r"C:\x\python.exe -m pip install alice-tools", False),
    ("powershell.exe -Command Get-Thing", False),
])
def test_is_alice(cmd, want):
    assert cw.is_alice(Proc(1, 0, "x.exe", cmd, 0.0)) is want


def test_chain_walks_up_to_the_core():
    procs = table(EXPLORER, CORE, PWSH, GH)
    assert [p.name for p in cw.chain(GH.pid, procs)] == ["gh.exe", "pwsh.exe", "pythonw.exe", "explorer.exe"]


def test_chain_stops_at_a_reused_parent_pid():
    # Windows reuses pids: a "parent" that started after its child is someone else.
    stranger = Proc(10, 4, "notepad.exe", "notepad", T + 5)
    assert [p.name for p in cw.chain(GH.pid, table(stranger, PWSH, GH))] == ["gh.exe", "pwsh.exe"]


def test_chain_survives_a_loop_and_an_unknown_pid():
    a, b = Proc(1, 2, "a.exe", "", 0.0), Proc(2, 1, "b.exe", "", 0.0)
    assert [p.name for p in cw.chain(1, table(a, b))] == ["a.exe", "b.exe"]
    assert cw.chain(99, table(a, b)) == []


def test_suspects_is_the_window_program_itself():
    assert cw.suspects(GH.pid, T, table(CORE, PWSH, GH)) == [GH]


def test_suspects_of_a_host_window_are_the_programs_started_just_before():
    # A conhost or Windows Terminal window belongs to the host, not to the program that asked for the console.
    old = Proc(50, 10, "git.exe", "git status", T - 30)
    got = cw.suspects(CONHOST.pid, T, table(CORE, CONHOST, PWSH, GH, old))
    assert got == [GH, PWSH]


def test_suspects_of_an_unknown_pid_fall_back_to_recent_programs():
    assert cw.suspects(999, T, table(CORE, PWSH)) == [PWSH]


def test_report_marks_alice_and_strangers():
    procs = table(EXPLORER, CORE, PWSH, GH, ASUS, ASUS_PS)
    mine = cw.report("ConsoleWindowClass", "C:\\pwsh.exe", GH.pid, T, procs)
    assert mine["alice"] is True and mine["kind"] == "console"
    assert mine["suspects"][0]["chain"][:3] == ["gh.exe(30)", "pwsh.exe(20)", "pythonw.exe(10)"]
    theirs = cw.report("CASCADIA_HOSTING_WINDOW_CLASS", "", ASUS_PS.pid, T, procs)
    assert theirs["alice"] is False and theirs["kind"] == "Windows Terminal"


def test_format_report_and_summary():
    procs = table(EXPLORER, CORE, PWSH, GH, ASUS, ASUS_PS)
    mine = cw.report("ConsoleWindowClass", "t", GH.pid, T, procs)
    theirs = cw.report("ConsoleWindowClass", "t", ASUS_PS.pid, T, procs)
    gone = cw.report("ConsoleWindowClass", "t", 999, T + 100, procs)
    text = cw.format_report(mine)
    assert "[ALICE]" in text and "pwsh.exe(20) <- pythonw.exe(10)" in text and "gh pr list" in text
    assert "[not ALICE]" in cw.format_report(theirs)
    assert "[unknown]" in cw.format_report(gone) and "exited" in cw.format_report(gone)
    assert cw.summary([mine, theirs, gone]) == "3 console window(s) appeared, 1 from ALICE's process tree: gh.exe x1."
    assert cw.summary([]) == "No console window appeared."


def test_merge_keeps_exited_programs_for_a_while_and_prefers_the_live_pid():
    tab: dict = {}
    assert cw.merge(tab, [CORE, GH], now=T) == {CORE.pid: CORE, GH.pid: GH}
    # gh exited: still known 30 s later, so a window that flashed can be traced; gone after KEEP.
    assert GH.pid in cw.merge(tab, [CORE], now=T + 30)
    assert GH.pid not in cw.merge(tab, [CORE], now=T + 30 + cw.KEEP + 1)
    # A reused pid: the process seen last wins.
    tab = {}
    cw.merge(tab, [GH], now=T)
    reused = Proc(GH.pid, 4, "notepad.exe", "notepad", T + 10)
    assert cw.merge(tab, [reused], now=T + 11)[GH.pid] is reused


def test_main_is_windows_only(monkeypatch, capsys):
    monkeypatch.setattr(sys, "platform", "linux")
    assert cw.main(["--seconds", "1"]) == 2
    assert "Windows" in capsys.readouterr().err
