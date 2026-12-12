"""alice/core/service.py enable_crash_log: a second start in one process closes the previous crash log."""

from __future__ import annotations

import faulthandler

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
