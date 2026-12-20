"""Live model benchmark (bench_live, issue #1354): `python -m tests.bench.bench_accuracy [-n 3] [--out live.json]`.

The same FixtureApp scenarios as `bench_speed`, but decided by the real decision engines and models from the user's
own config (`alice reflex` builds them the same way), so it needs the configured API keys and the network. The app is
still the in-process FixtureApp: no window is opened and no OS input is sent, only the model is real.

Per scenario it reports the verified completion rate, the false-done count, time to first action (TTFA =
t_first_action - t_request, from the Six Clocks row), end-to-end time to the verified end, model calls and the USD
estimate. It never runs in CI (it costs money and depends on the model); `bench_speed` is the CI gate.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path
from typing import Any

from tests.bench.bench_speed import summary
from tests.bench.scenarios import SCENARIO_NAMES, SCENARIOS, Scenario, judge
from tests.fixtures.fixture_app import FixtureObserver


def _span_ms(row: dict[str, Any], start: str, end: str) -> float | None:
    a, b = row.get(start), row.get(end)
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return round((b - a) * 1000, 1)
    return None


def run_live(ctx: Any, sc: Scenario, trace_dir: Path) -> dict[str, Any]:
    from alice.reflex.agent import for_context
    from alice.telemetry.clocks import load_traces

    app = sc.new_app()
    agent = for_context(ctx, FixtureObserver(app), emit=lambda s: None)
    agent.trace_path = None
    agent.trace_dir = trace_dir
    res = agent.run(sc.goal, max_steps=12, inputs=dict(sc.inputs))
    row = (load_traces(trace_dir, "reflex") or [{}])[-1]
    return {"scenario": sc.name, "status": res.status, **judge(sc, res.status, app),
            "ttfa_ms": _span_ms(row, "t_request", "t_first_action"),
            "e2e_ms": _span_ms(row, "t_request", "t_verified_done"),
            "total_ms": _span_ms(row, "t_request", "t_total"),
            "llm_calls": row.get("llm_calls", 0), "usd_est": row.get("usd_est", 0.0)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m tests.bench.bench_accuracy", description=__doc__.split("\n\n")[0])
    ap.add_argument("-n", "--iterations", type=int, default=3)
    ap.add_argument("--scenario", action="append", choices=SCENARIO_NAMES)
    ap.add_argument("--out", type=Path)
    args = ap.parse_args(argv)

    from alice.config import load_config
    from alice.decider import Decider
    from alice.providers.router import Router
    from alice.tools.base import ToolContext

    cfg = load_config()
    router = Router(cfg)
    ctx = ToolContext(cwd=Path.cwd(), config=cfg, router=router, decider=Decider.from_config(cfg, router))
    chosen = [s for s in SCENARIOS if not args.scenario or s.name in args.scenario]
    runs: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="alice-bench-live-") as tmp:
        for i in range(max(1, args.iterations)):
            for sc in chosen:
                r = run_live(ctx, sc, Path(tmp))
                runs.append(r)
                print(f"[{i + 1}] {sc.name}: {r['status']} pass={r['pass']} ttfa={r['ttfa_ms']} ms", file=sys.stderr)
    per = {}
    for sc in chosen:
        mine = [r for r in runs if r["scenario"] == sc.name]
        per[sc.name] = {
            "runs": len(mine), "verified_completion": sum(r["pass"] for r in mine) / len(mine),
            "false_done": sum(r["false_done"] for r in mine),
            "ttfa_ms": summary([r["ttfa_ms"] for r in mine if r["ttfa_ms"] is not None]),
            "e2e_ms": summary([r["e2e_ms"] for r in mine if r["e2e_ms"] is not None]),
            "llm_calls": sum(int(r["llm_calls"] or 0) for r in mine),
            "usd_est": round(sum(float(r["usd_est"] or 0) for r in mine), 6)}
    result = {"bench": "live", "iterations": max(1, args.iterations), "runs": len(runs),
              "passes": sum(r["pass"] for r in runs), "false_done_count": sum(r["false_done"] for r in runs),
              "per_scenario": per}
    text = json.dumps(result, indent=1)
    if args.out:
        args.out.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 1 if result["false_done_count"] else 0


if __name__ == "__main__":
    sys.exit(main())
