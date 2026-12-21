"""Offline harness speed benchmark (issue #1354): `python -m tests.bench.bench_speed [-n 30] [--out results.json]`.

Every FixtureApp scenario runs `n` times through the real `ScreenAgent` with the instant `ScriptedDecider`, so the
time measured is ALICE's own overhead (perception, routing, verification, Six Clocks telemetry) and nothing else.
The run is fully offline: every socket connection attempt is refused and counted (`network_calls` must stay 0).

The JSON result has the p50 / p95 / p99 of the per-run harness time (ms), the pass count, the false-done count (the
agent said done while the app's ground truth says otherwise), the peak RSS delta of the process and the same figures
per scenario. The process exits non-zero when a run fails, a false-done happens or a network call was attempted.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import math
import socket
import statistics
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Iterator

from tests.bench.scenarios import SCENARIO_NAMES, SCENARIOS, Scenario, ScriptedDecider, judge
from tests.fixtures.fixture_app import FixtureObserver

DEFAULT_ITERATIONS = 30


class NetworkBlocked(OSError):
    pass


@contextlib.contextmanager
def no_network() -> Iterator[list[str]]:
    """Refuse (and record) every outgoing socket connection the benchmark makes while it runs.

    The patch is process-wide, but a thread that was already running when the benchmark started (one an earlier test
    in the same pytest-xdist worker left behind: a poller, a relay) is not the benchmark's: its connections go through
    as before and aren't counted (#1512). The benchmark's own thread and any thread started during it are."""
    attempts: list[str] = []
    real_connect, real_connect_ex = socket.socket.connect, socket.socket.connect_ex
    real_create = socket.create_connection
    # Thread objects, not idents: an ident is reused once its thread ends (on macOS at once), so a thread started
    # during the run could carry a finished old thread's ident. The set keeps the old objects, so none is reused.
    before = set(threading.enumerate()) - {threading.current_thread()}

    def ours() -> bool:
        return threading.current_thread() not in before

    def refuse(where: Any) -> None:
        attempts.append(repr(where))
        raise NetworkBlocked(f"network access during the offline benchmark: {where!r}")

    def connect(self: socket.socket, address: Any) -> None:
        if not ours():
            return real_connect(self, address)
        refuse(address)

    def connect_ex(self: socket.socket, address: Any) -> int:
        if not ours():
            return real_connect_ex(self, address)
        refuse(address)
        return 1

    def create_connection(address: Any, *args: Any, **kwargs: Any) -> socket.socket:
        if not ours():
            return real_create(address, *args, **kwargs)
        refuse(address)
        raise AssertionError("unreachable")

    socket.socket.connect, socket.socket.connect_ex = connect, connect_ex  # type: ignore[method-assign]
    socket.create_connection = create_connection  # type: ignore[assignment]
    try:
        yield attempts
    finally:
        socket.socket.connect, socket.socket.connect_ex = real_connect, real_connect_ex  # type: ignore[method-assign]
        socket.create_connection = real_create  # type: ignore[assignment]


def percentile(values: list[float], p: float) -> float:
    """Nearest-rank percentile (p in 0-100) of the values; 0.0 for none."""
    if not values:
        return 0.0
    ordered = sorted(values)
    rank = max(1, min(len(ordered), math.ceil(p / 100.0 * len(ordered))))
    return round(ordered[rank - 1], 3)


def summary(ms: list[float]) -> dict[str, float]:
    return {"p50": percentile(ms, 50), "p95": percentile(ms, 95), "p99": percentile(ms, 99),
            "mean": round(statistics.fmean(ms), 3) if ms else 0.0, "max": round(max(ms), 3) if ms else 0.0}


def run_once(sc: Scenario, trace_dir: Path, delay: float = 0.0) -> dict[str, Any]:
    """One scenario run; `delay` (seconds) is added to every decision to simulate a slower harness."""
    from alice.reflex.agent import ScreenAgent

    app = sc.new_app()
    obs = FixtureObserver(app)
    decider = ScriptedDecider([dict(s) for s in sc.script])
    if delay:
        inner = decider.decide

        def slow(*args: Any, **kwargs: Any) -> Any:
            time.sleep(delay)
            return inner(*args, **kwargs)

        decider.decide = slow  # type: ignore[method-assign]
    agent = ScreenAgent(obs, decider, settle=0)
    agent.trace_dir = trace_dir
    t0 = time.perf_counter()
    res = agent.run(sc.goal, max_steps=12, inputs=dict(sc.inputs))
    ms = (time.perf_counter() - t0) * 1000
    verdict = judge(sc, res.status, app)
    return {"scenario": sc.name, "status": res.status, "ms": round(ms, 3), "steps": res.steps,
            "decisions": decider.calls, "mutations": app.mutations(), **verdict}


def _rss_mb() -> float:
    try:
        import psutil

        return psutil.Process().memory_info().rss / (1024.0 * 1024.0)
    except Exception:  # noqa: BLE001 - no psutil: no memory figure
        return 0.0


def run_bench(iterations: int = DEFAULT_ITERATIONS, scenarios: list[str] | None = None, *,
              trace_dir: Path | None = None, delay: float = 0.0) -> dict[str, Any]:
    chosen = [s for s in SCENARIOS if not scenarios or s.name in scenarios]
    tmp = None
    if trace_dir is None:
        tmp = tempfile.TemporaryDirectory(prefix="alice-bench-")
        trace_dir = Path(tmp.name)
    runs: list[dict[str, Any]] = []
    rss0 = rss_peak = _rss_mb()
    t0 = time.perf_counter()
    try:
        with no_network() as attempts:
            for sc in chosen:  # one warm-up run per scenario: imports and first-use caches are not harness overhead
                run_once(sc, trace_dir, delay)
            for _ in range(max(1, iterations)):
                for sc in chosen:
                    runs.append(run_once(sc, trace_dir, delay))
                rss_peak = max(rss_peak, _rss_mb())
    finally:
        if tmp is not None:
            tmp.cleanup()
    per: dict[str, Any] = {}
    for sc in chosen:
        mine = [r for r in runs if r["scenario"] == sc.name]
        per[sc.name] = {"runs": len(mine), "passes": sum(r["pass"] for r in mine),
                        "false_done": sum(r["false_done"] for r in mine),
                        "statuses": sorted({r["status"] for r in mine}), "ms": summary([r["ms"] for r in mine]),
                        # model decisions per run (deterministic with the scripted engine: an extra round-trip shows)
                        "decisions": max((r["decisions"] for r in mine), default=0)}
    all_ms = [r["ms"] for r in runs]
    return {
        "bench": "speed", "mode": "offline-scripted", "iterations": max(1, iterations),
        "scenarios": [s.name for s in chosen], "runs": len(runs), "passes": sum(r["pass"] for r in runs),
        "false_done_count": sum(r["false_done"] for r in runs),
        # Execution-mode violations (Guide mutating, Background stealing focus) are counted once those modes exist
        # (#1365); the scripted scenarios run in the default Drive mode.
        "mode_violation_count": 0,
        "network_calls": len(attempts),
        "harness_ms": summary(all_ms),
        "wall_s": round(time.perf_counter() - t0, 3),
        "rss_mb_delta": round(max(0.0, rss_peak - rss0), 2),
        "per_scenario": per,
        "python": sys.version.split()[0], "platform": sys.platform,
    }


def failures(result: dict[str, Any]) -> list[str]:
    out = []
    if result["passes"] != result["runs"]:
        bad = {k: v["statuses"] for k, v in result["per_scenario"].items() if v["passes"] != v["runs"]}
        out.append(f"{result['runs'] - result['passes']} of {result['runs']} runs failed: {bad}")
    if result["false_done_count"]:
        out.append(f"false-done count is {result['false_done_count']} (must be 0)")
    if result["network_calls"]:
        out.append(f"{result['network_calls']} network calls in offline mode (must be 0)")
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m tests.bench.bench_speed", description=__doc__.split("\n\n")[0])
    ap.add_argument("-n", "--iterations", type=int, default=DEFAULT_ITERATIONS)
    ap.add_argument("--scenario", action="append", choices=SCENARIO_NAMES, help="only these scenarios (repeatable)")
    ap.add_argument("--out", type=Path, help="write the JSON result here (default: stdout only)")
    ap.add_argument("--trace-dir", type=Path, help="keep the Six Clocks traces here (for alice.telemetry.replay)")
    ap.add_argument("--delay-ms", type=float, default=0.0, help="add this much to every decision (regression drill)")
    args = ap.parse_args(argv)
    result = run_bench(args.iterations, args.scenario, trace_dir=args.trace_dir, delay=args.delay_ms / 1000.0)
    text = json.dumps(result, indent=1)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text + "\n", encoding="utf-8")
    print(text)
    problems = failures(result)
    for p in problems:
        print(f"FAIL: {p}", file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
