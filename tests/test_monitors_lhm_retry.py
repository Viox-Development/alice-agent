"""LibreHardwareMonitor may start after ALICE at login: a first miss must not turn the CPU temperature off for good."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from alice.core import monitors

LHM_OUT = "/amdcpu/0/temperature/2|61,5\n/gpu-nvidia/0/temperature/0|70\n"


@pytest.fixture
def lhm(monkeypatch):
    """A Windows PCMonitor with no psutil temperatures, a clock we move and a PowerShell we script."""
    state = SimpleNamespace(now=1_000_000.0, answer=None, calls=0)
    monkeypatch.setattr(monitors.time, "monotonic", lambda: state.now)
    monkeypatch.setattr(monitors.psutil, "cpu_percent", lambda interval=None: 0.0)
    monkeypatch.setattr(monitors.psutil, "sensors_temperatures", lambda: {}, raising=False)
    monkeypatch.setattr(monitors.shutil, "which", lambda name: None)

    def run(cmd, timeout=5):
        assert cmd[0] == "powershell"
        state.calls += 1
        return state.answer

    monkeypatch.setattr(monitors, "_run", run)
    mon = monitors.PCMonitor()
    mon._lhm = True
    state.mon = mon
    return state


def test_retries_after_a_miss_and_picks_up_lhm_once_it_runs(lhm):
    assert lhm.mon._temps() == [] and lhm.calls == 1
    lhm.answer = LHM_OUT  # LibreHardwareMonitor started a moment later
    lhm.now += monitors.LHM_EVERY
    assert lhm.mon._temps() == [] and lhm.calls == 1  # not asked again every minute while it was missing
    lhm.now += monitors.LHM_RETRY
    assert lhm.mon._temps() == [("pc.cpu.temp", 61.5, None)] and lhm.calls == 2


def test_keeps_retrying_slowly_while_lhm_is_missing(lhm):
    for _ in range(3):
        assert lhm.mon._temps() == []
        lhm.now += monitors.LHM_RETRY
    assert lhm.calls == 3 and lhm.mon._lhm is True


def test_reads_once_a_minute_while_lhm_answers(lhm):
    lhm.answer = LHM_OUT
    assert lhm.mon._temps() == [("pc.cpu.temp", 61.5, None)]
    lhm.now += monitors.LHM_EVERY / 2
    assert lhm.mon._temps() == [("pc.cpu.temp", 61.5, None)] and lhm.calls == 1  # last value reused
    lhm.now += monitors.LHM_EVERY / 2
    lhm.mon._temps()
    assert lhm.calls == 2


def test_lhm_closing_later_drops_stale_value_and_slows_down(lhm):
    lhm.answer = LHM_OUT
    assert lhm.mon._temps()
    lhm.answer = None  # LibreHardwareMonitor was closed
    lhm.now += monitors.LHM_EVERY
    assert lhm.mon._temps() == []  # no stale temperature
    lhm.now += monitors.LHM_EVERY
    lhm.mon._temps()
    assert lhm.calls == 2


def test_retry_is_slower_than_normal_reads():
    assert monitors.LHM_RETRY > monitors.LHM_EVERY >= 60


def test_off_windows_lhm_is_never_asked(lhm):
    lhm.mon._lhm = False
    assert lhm.mon._temps() == [] and lhm.calls == 0
