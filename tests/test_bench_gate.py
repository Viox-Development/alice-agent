"""The computer-use CI gate (issue #1355): passes on the committed baseline, fails on planted regressions."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests.bench import gate

ROOT = Path(__file__).resolve().parents[1]


def _result(**over):
    base = {"runs": 10, "passes": 10, "false_done_count": 0, "mode_violation_count": 0, "network_calls": 0,
            "harness_ms": {"p50": 1.0, "p95": 3.0, "p99": 3.5}, "calibration_ms": 10.0, "rss_mb_delta": 5.0,
            "scenarios": ["search"], "per_scenario": {"search": {"runs": 10, "passes": 10, "statuses": ["done"],
                                                                 "decisions": 3}}}
    base.update(over)
    return base


BASE = {**gate.DEFAULTS, "p95_norm": 0.3, "decisions": {"search": 3}}


def test_clean_result_passes_every_gate():
    fails, rows = gate.evaluate(_result(), BASE)
    assert fails == [] and all(r[3] == "ok" for r in rows)


def test_p95_needs_both_the_percentage_and_the_absolute_floor():
    # +50% but only +1.5 ms: noise on a ~3 ms run, not a regression
    assert gate.evaluate(_result(harness_ms={"p50": 1, "p95": 4.5, "p99": 5}), BASE)[0] == []
    # +200 ms: fails
    fails, _ = gate.evaluate(_result(harness_ms={"p50": 1, "p95": 203.0, "p99": 210}), BASE)
    assert len(fails) == 1 and "p95 regressed" in fails[0]
    # a machine twice as slow (calibration doubles) with twice the harness time is not a regression
    assert gate.evaluate(_result(harness_ms={"p50": 2, "p95": 6.0, "p99": 7}, calibration_ms=20.0), BASE)[0] == []


@pytest.mark.parametrize("key,label", [("false_done_count", "false-done"), ("mode_violation_count", "mode"),
                                       ("network_calls", "network")])
def test_counters_must_be_zero(key, label):
    fails, _ = gate.evaluate(_result(**{key: 1}), BASE)
    assert len(fails) == 1 and label in fails[0]


def test_extra_model_round_trip_fails():
    r = _result()
    r["per_scenario"]["search"]["decisions"] = 4
    fails, _ = gate.evaluate(r, BASE)
    assert len(fails) == 1 and "extra round-trip" in fails[0]


def test_failed_runs_and_rss_budget():
    r = _result(passes=9, rss_mb_delta=100.0)
    r["per_scenario"]["search"]["passes"] = 9
    fails, _ = gate.evaluate(r, BASE)
    assert any("scenario runs failed" in f for f in fails) and any("RSS" in f for f in fails)


def test_committed_baseline_passes_and_planted_regressions_fail(tmp_path):
    # The suite runs in parallel on loaded runners: timing noise is the CI job's business, not this test's. A wider
    # floor keeps this test about the gates; a planted 200 ms sleep per decision still clears it by far.
    relaxed = tmp_path / "baseline.json"
    relaxed.write_text(json.dumps({**gate.load_baseline(), "p95_floor_ms": 100.0}), encoding="utf-8")
    # In a process of its own, as the CI job runs it: the memory counted is the whole process's, and other tests' threads
    # and models are in this one (148 MB on a Mac once, where the harness takes a few).
    r = subprocess.run([sys.executable, "-m", "tests.bench.gate", "-n", "5", "--baseline", str(relaxed)], capture_output=True,
                       text=True, encoding="utf-8", timeout=300, cwd=Path(__file__).parents[1], env={**os.environ, "PYTHONUTF8": "1"})
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-2000:]
    _, fails, _ = gate.run_gate(2, inject="skip-verify", baseline_path=relaxed)
    assert any("false-done" in f for f in fails)
    _, fails, _ = gate.run_gate(1, inject="sleep200", baseline_path=relaxed)
    assert any("p95 regressed" in f for f in fails)


def test_injection_is_undone_afterwards():
    import tests.fixtures.fixture_app as fx

    real = fx.verify_text
    with gate.injected("skip-verify"):
        assert fx.verify_text is not real
    assert fx.verify_text is real
    with pytest.raises(ValueError):
        with gate.injected("nope"):
            pass


def test_cli_writes_report_summary_and_baseline(tmp_path, monkeypatch, capsys):
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    out = tmp_path / "bench.json"
    relaxed = tmp_path / "relaxed.json"
    # This test is about what the CLI writes, not about speed (#1446): with -n 2 the p95 is the single slowest of 10
    # runs, and one 1.2 s stall on a loaded Windows runner failed a 100 ms floor. The timing gate itself is checked by
    # test_committed_baseline_passes_and_planted_regressions_fail.
    relaxed.write_text(json.dumps({**gate.load_baseline(), "p95_floor_ms": 600_000.0, "rss_budget_mb": 4096.0}), encoding="utf-8")
    assert gate.main(["-n", "2", "--out", str(out), "--baseline", str(relaxed)]) == 0
    assert "Computer use benchmark gate" in summary.read_text(encoding="utf-8")
    assert json.loads(out.read_text(encoding="utf-8"))["calibration_ms"] > 0
    new = tmp_path / "baseline.json"
    new.write_text(json.dumps({"p95_norm": 1.0, "rss_budget_mb": 99.0}), encoding="utf-8")
    assert gate.main(["-n", "2", "--baseline", str(new), "--update-baseline"]) == 0
    data = json.loads(new.read_text(encoding="utf-8"))
    assert data["rss_budget_mb"] == 99.0 and data["decisions"]["search"] == 3 and data["p95_norm"] > 0


def test_workflow_runs_the_gate_on_computer_use_paths():
    text = (ROOT / ".github" / "workflows" / "computer-use-bench.yml").read_text(encoding="utf-8")
    for path in ("alice/reflex/**", "alice/tools/desktop.py", "alice/tools/computer.py", "alice/tools/browser.py",
                 "alice/hud/**"):
        assert f'"{path}"' in text
    assert "python -m tests.bench.gate" in text and "--inject" in text and "timeout-minutes: 10" in text


def test_calibration_is_positive_and_stable_enough():
    # Best of 5, and a loose bound: the other xdist workers take the CPU at random moments (#1430). The perf gate
    # itself calibrates in a job of its own.
    a, b = gate.calibrate(5), gate.calibrate(5)
    assert a > 0 and b > 0 and max(a, b) / min(a, b) < 10
