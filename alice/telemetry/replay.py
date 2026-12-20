"""Replay a Six Clocks trace step by step (issue #1354).

`python -m alice.telemetry.replay [FILE] [--last N] [--task-type reflex] [--json]` reads the JSONL rows the Six
Clocks tracker writes (``six_clocks.jsonl``, or a benchmark's ``results.jsonl``) and prints, for each task, a per-step
timing table with the six per-step clocks:

    obs     reading the screen (UIA tree / DOM snapshot / OCR)
    net     the decision engine's own reported latency (network + remote inference), when it reports one
    inf     the whole decision call as the harness saw it (net + local overhead)
    act     dispatching the input (UIA / DOM / OS)
    verify  judging the previous action from the next screen (post-action verification, #1362)
    total   the sum of the stages measured for that step

A step whose action was not confirmed is flagged ``UNVERIFIED`` (or ``FAILED``); a task that ended ``verified`` while
its last gated step was not confirmed is flagged ``FALSE-DONE`` (the verification contract should make that
impossible, so the flag points at a bug). Reading a trace never touches the screen, the network or a model.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

STAGES = ("obs", "net", "inf", "act", "verify")
# `net` is part of `inf` (the engine's latency is measured inside the decision call), so it is not added twice.
TOTAL_STAGES = ("obs", "inf", "act", "verify")


@dataclass
class StepReport:
    n: Any
    action: str
    item: str
    stages: dict[str, float | None]
    outcome: str = ""

    @property
    def total(self) -> float:
        return round(sum(v for k, v in self.stages.items() if k in TOTAL_STAGES and v is not None), 2)

    @property
    def flag(self) -> str:
        if self.outcome == "unverified":
            return "UNVERIFIED"
        if self.outcome == "failed":
            return "FAILED"
        return ""


@dataclass
class TaskReport:
    goal: str
    task_type: str
    status: str
    steps: list[StepReport] = field(default_factory=list)
    ttfa_ms: float | None = None
    total_ms: float | None = None
    llm_calls: int = 0
    false_done: bool = False

    @property
    def flags(self) -> list[str]:
        out = [s.flag for s in self.steps if s.flag]
        if self.false_done:
            out.append("FALSE-DONE")
        return out


def _ms(row: dict[str, Any], key: str) -> float | None:
    v = row.get(key)
    return round(float(v), 2) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _span_ms(row: dict[str, Any], start: str, end: str) -> float | None:
    a, b = row.get(start), row.get(end)
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return round((float(b) - float(a)) * 1000, 2)
    return None


def step_report(step: dict[str, Any]) -> StepReport:
    stages = {name: _ms(step, f"{name}_ms") for name in STAGES}
    if stages["inf"] is None:
        stages["inf"] = _ms(step, "ms")  # older rows: the decision time was the step's only timing
    return StepReport(step.get("n", step.get("step")), str(step.get("action") or ""), str(step.get("item") or ""),
                      stages, str(step.get("outcome") or ""))


def is_false_done(row: dict[str, Any]) -> bool:
    """A task reported as verified whose last step with a verification outcome was not verified."""
    if str(row.get("status") or "") != "verified":
        return False
    judged = [s for s in row.get("steps") or [] if isinstance(s, dict) and s.get("outcome")]
    return bool(judged) and judged[-1].get("outcome") != "verified"


def task_report(row: dict[str, Any]) -> TaskReport:
    steps = [step_report(s) for s in row.get("steps") or [] if isinstance(s, dict)]
    return TaskReport(
        goal=str(row.get("goal") or ""), task_type=str(row.get("task_type") or ""),
        status=str(row.get("status") or ""), steps=steps,
        ttfa_ms=_span_ms(row, "t_request", "t_first_action"), total_ms=_span_ms(row, "t_request", "t_total"),
        llm_calls=int(row.get("llm_calls") or 0), false_done=is_false_done(row))


def read_rows(path: Path) -> list[dict[str, Any]]:
    """JSONL rows of a trace file; unreadable lines are skipped (a trace is written while tasks run)."""
    rows: list[dict[str, Any]] = []
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return rows
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def _cell(v: float | None) -> str:
    return "-" if v is None else f"{v:.1f}"


def format_task(rep: TaskReport) -> str:
    head = f"{rep.task_type or 'task'}: {rep.goal[:70]!r} -> {rep.status}"
    extra = []
    if rep.ttfa_ms is not None:
        extra.append(f"TTFA {rep.ttfa_ms:.1f} ms")
    if rep.total_ms is not None:
        extra.append(f"total {rep.total_ms:.1f} ms")
    extra.append(f"{rep.llm_calls} model calls")
    lines = [head + "  (" + ", ".join(extra) + ")"]
    if rep.steps:
        cols = ("#", "action", *STAGES, "total", "flag")
        table = [cols]
        for s in rep.steps:
            table.append((str(s.n), (s.action + (f" {s.item}" if s.item else ""))[:40],
                          *(_cell(s.stages[k]) for k in STAGES), _cell(s.total), s.flag))
        widths = [max(len(r[i]) for r in table) for i in range(len(cols))]
        for r in table:
            lines.append("  " + "  ".join(c.ljust(w) if i in (1, len(cols) - 1) else c.rjust(w)
                                           for i, (c, w) in enumerate(zip(r, widths))).rstrip())
    if rep.false_done:
        lines.append("  FALSE-DONE: reported verified, but the last judged step was not verified")
    return "\n".join(lines)


def replay(rows: Iterable[dict[str, Any]]) -> list[TaskReport]:
    return [task_report(r) for r in rows]


def main(argv: list[str] | None = None) -> int:
    from alice.telemetry.clocks import TRACE_FILE, default_trace_dir

    ap = argparse.ArgumentParser(prog="python -m alice.telemetry.replay",
                                 description="Per-step Six Clocks breakdown of saved traces.")
    ap.add_argument("file", nargs="?", help=f"trace file (default: {default_trace_dir() / TRACE_FILE})")
    ap.add_argument("--last", type=int, default=10, help="show only the last N tasks (0: all)")
    ap.add_argument("--task-type", default="", help="only tasks of this type (reflex, computer_agent, ...)")
    ap.add_argument("--json", action="store_true", help="print the reports as JSON")
    args = ap.parse_args(argv)
    path = Path(args.file) if args.file else default_trace_dir() / TRACE_FILE
    rows = [r for r in read_rows(path) if not args.task_type or r.get("task_type") == args.task_type]
    if args.last > 0:
        rows = rows[-args.last:]
    reports = replay(rows)
    if args.json:
        print(json.dumps([{"goal": r.goal, "task_type": r.task_type, "status": r.status, "ttfa_ms": r.ttfa_ms,
                           "total_ms": r.total_ms, "llm_calls": r.llm_calls, "flags": r.flags,
                           "steps": [{"n": s.n, "action": s.action, "item": s.item, **s.stages, "total": s.total,
                                      "flag": s.flag} for s in r.steps]} for r in reports], indent=1))
    else:
        if not reports:
            print(f"no traces in {path}")
        for r in reports:
            print(format_task(r))
            print()
    # Non-zero when a trace shows a false-done: usable as a check in scripts.
    return 1 if any(r.false_done for r in reports) else 0


if __name__ == "__main__":
    sys.exit(main())
