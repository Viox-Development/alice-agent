"""alice/core/service.py enable_crash_log: a second start in one process closes the previous crash log."""

from __future__ import annotations

import faulthandler
import os

from alice.config import alice_home
from alice.core import service


def test_enable_crash_log_twice_closes_the_first_file(monkeypatch):
    enabled = []
    # Record instead of pointing the test process's faulthandler at a file that pytest deletes afterwards.
    monkeypatch.setattr(faulthandler, "enable", lambda f, all_threads=False: enabled.append((f, all_threads)))
    monkeypatch.setattr(service, "_crash_file", None)
    alice_home().mkdir(parents=True, exist_ok=True)

    service.enable_crash_log()
    first = service._crash_file  # noqa: SLF001
    service.enable_crash_log()
    second = service._crash_file  # noqa: SLF001

    assert first is not None and second is not None and first is not second
    assert first.closed and not second.closed
    assert [f for f, _ in enabled] == [first, second] and all(a for _, a in enabled)
    text = (alice_home() / "core-crash.log").read_text(encoding="utf-8")
    assert text.count("core started (pid") == 2
    second.close()


def test_enable_crash_log_keeps_going_when_the_log_cannot_be_opened(monkeypatch, tmp_path):
    monkeypatch.setattr(service, "_crash_file", None)
    monkeypatch.setattr(service, "alice_home", lambda: tmp_path / "missing" / "home")
    service.enable_crash_log()
    assert service._crash_file is None  # noqa: SLF001


_COM = "Windows fatal exception: code 0x8001010d\n\nThread 0x1 (most recent call first):\n  File \"a.py\", line 1 in f\n\n"
_REAL = "Windows fatal exception: access violation\n\nCurrent thread 0x2 (most recent call first):\n  Garbage-collecting\n\n"


def _start(monkeypatch):
    monkeypatch.setattr(faulthandler, "enable", lambda f, all_threads=False: None)
    monkeypatch.setattr(service, "_crash_file", None)
    service.enable_crash_log()
    service._crash_file.close()  # noqa: SLF001
    return (alice_home() / "core-crash.log").read_text(encoding="utf-8")


def test_a_start_takes_the_handled_com_errors_out_and_keeps_the_crashes(monkeypatch):
    alice_home().mkdir(parents=True, exist_ok=True)
    log = alice_home() / "core-crash.log"
    # the last one: another thread's header in the middle of a line, as faulthandler writes them now and then
    torn = 'Thread 0x3 (most recent call first):\n  File "b.py"Windows fatal exception: access violation\n\n'
    log.write_text("\n--- 2026-01-01 10:00:00 core started (pid 1)\n" + _COM + _REAL + _COM
                   + "Windows fatal exception: stack overflow\n\n" + _COM + torn
                   + "--- 2026-01-02 10:00:00 core started (pid 2)\n" + _COM, encoding="utf-8")

    text = _start(monkeypatch)

    assert "0x8001010d" not in text
    assert _REAL in text and "stack overflow" in text and 'access violation\n\n--- 2026-01-02' in text
    assert text.count("core started (pid") == 3
    assert not (alice_home() / "core-crash.log.1").exists()  # nothing says a run broke off


def test_a_start_says_how_the_last_run_ended(monkeypatch, capsys):
    alice_home().mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(service.psutil, "boot_time", lambda: 0.0)
    assert "last run" not in _start(monkeypatch)  # nothing is known before the first one

    service.mark_ended()
    assert "; the last run ended normally" in _start(monkeypatch)

    (alice_home() / "core-crash.log").write_text(_COM, encoding="utf-8")
    service.run_path().write_text("999999999 100.0", encoding="utf-8")  # another core, never marked as ended
    text = _start(monkeypatch)
    assert "the last run (pid 999999999) did NOT end normally: it crashed or was killed\n" in text
    assert "0x8001010d" not in text
    assert "0x8001010d" in (alice_home() / "core-crash.log.1").read_text(encoding="utf-8")  # the file as it was
    assert "did NOT end normally" in capsys.readouterr().err  # core.log says it too

    monkeypatch.setattr(service.psutil, "boot_time", lambda: 200.0)
    service.run_path().write_text("999999999 100.0", encoding="utf-8")
    assert "or the PC shut down" in _start(monkeypatch)


def test_an_update_restart_is_a_normal_end_and_another_process_changes_nothing(monkeypatch):
    from alice import updater
    from alice.tools import browser

    monkeypatch.setattr(browser, "kill_playwright_drivers", lambda: None)
    alice_home().mkdir(parents=True, exist_ok=True)
    service.run_path().write_text("999999999 100.0", encoding="utf-8")
    updater._before_exit()  # noqa: SLF001 - an app leaving while some other core runs
    assert service.run_path().read_text(encoding="utf-8") == "999999999 100.0"

    service.run_path().write_text(f"{os.getpid()} 100.0", encoding="utf-8")
    updater._before_exit()  # noqa: SLF001
    assert service.run_path().read_text(encoding="utf-8") == "ended"
