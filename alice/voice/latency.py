"""Voice mode latency: the time elapsed from when the user stops speaking until ALICE's first audio, for each turn.

There used to be "live response latency" lines in voice.log, but they were scattered; where the slowness came from
(tool, model, or which path) was found by guesswork. Each turn writes a row to ~/.alice/voice/latency.jsonl;
`alice voice latency` and the core's weekly notification summarize from here.
"""

from __future__ import annotations

import json
import math
import statistics
import threading
import time
from pathlib import Path
from typing import Any

KEEP_DAYS = 30
STAGES = (("think_s", "model"), ("read_s", "reading the screen"), ("pick_s", "choosing"), ("click_s", "click"))
_lock = threading.Lock()


def log_path() -> Path:
    from alice.config import alice_home

    return alice_home() / "voice" / "latency.jsonl"


def record(kind: str, seconds: float, **extra: Any) -> None:
    """Latency of a turn. kind: "live" (Gemini Live), "classic" (transcribe + model + audio), "bar" (the ALICE Live
    bar, from the last word to the first action) or "instant" (a plain command there, from its words to the action),
    or "routing" (Jev choosing the model for a Live request, which no longer waits for it: #1583)."""
    row = {"ts": round(time.time(), 1), "kind": kind, "s": round(float(seconds), 2)}
    row.update({k: v for k, v in extra.items() if v is not False and v not in (None, "")})  # 0 ms is a time too
    path = log_path()
    try:
        with _lock:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
            if path.stat().st_size > 512_000:  # ~5000 turns: drop older ones
                rows = load(KEEP_DAYS)
                path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    except OSError:
        pass  # latency stats are optional; never break a turn
    if kind in ("instant", "routing"):
        return  # no model answered: the command wrote its own trace (alice/reflex/instant.py), routing is no turn
    try:
        _trace_turn(kind, seconds, row)
    except Exception:  # noqa: BLE001 - telemetry is optional too; never break a turn
        pass


def _trace_turn(kind: str, seconds: float, row: dict[str, Any]) -> None:
    """Write the Six Clocks trace of a spoken turn (task_type "voice", issue #1353).

    A voice answer is streamed, so only the stages the turn actually measured are filled: t_request is the end of
    speech (where the measured wait starts), the first sound the user heard is both the acknowledgement and the
    model's intent (t_feedback == t_first_intent), there is no OS/DOM action and no post-action read-back (those
    stay empty), and t_total is that first sound too. One answer is one System Two call.
    """
    from alice.telemetry.clocks import SixClocksTracker

    first = time.time()
    clocks = SixClocksTracker("voice", f"voice {kind}", measure_resources=False, t_request=first - float(seconds))
    clocks.mark_feedback(t=first)
    clocks.mark_intent(tier="s2", t=first)
    clocks.finalize(status="unverified", meta={k: v for k, v in row.items() if k not in ("ts", "kind", "s")})


def load(days: float = 7) -> list[dict[str, Any]]:
    cutoff = time.time() - days * 86400
    try:
        lines = log_path().read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    rows = []
    for line in lines:
        try:
            r = json.loads(line)
        except ValueError:
            continue
        # A hand-edited or half-written row ("ts": "x", no "kind", "s": true) used to stop summary() with a
        # TypeError or KeyError, so `alice voice latency` and the weekly report failed for the whole file.
        if not isinstance(r, dict) or not isinstance(r.get("kind"), str):
            continue
        ts, s = r.get("ts"), r.get("s")
        if not _number(ts) or not _number(s) or ts < cutoff:
            continue
        rows.append(r)
    return rows


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and not math.isnan(value)


def _p(values: list[float], q: float) -> float:
    if len(values) == 1:
        return values[0]
    return statistics.quantiles(values, n=100, method="inclusive")[int(q) - 1]


def summary(days: float = 7) -> str:
    """Turn count per path, median, worst 10%, and tool/no-tool difference. Returns "" if no records."""
    # The one live model (#1590) and the path it stands in for, side by side
    rows = [{**r, "kind": r["kind"] + ", one live model"} if _one_model(r) else r for r in load(days)]
    if not rows:
        return ""
    lines = []
    for kind in dict.fromkeys(r["kind"] for r in rows):
        vals = sorted(r["s"] for r in rows if r["kind"] == kind)
        line = (f"{kind}: {len(vals)} turns, median {statistics.median(vals):.1f} s, slowest 10% "
                f"above {_p(vals, 90):.1f} s, longest {vals[-1]:.1f} s")
        if kind == "instant":
            line += " (0 model calls)"
        elif kind == "routing":
            line += " (beside the first model call: the request did not wait for it)"
        tool = [r["s"] for r in rows if r["kind"] == kind and r.get("tools")]
        plain = [r["s"] for r in rows if r["kind"] == kind and not r.get("tools")]
        if tool and plain:
            line += f" (turns with tools median {statistics.median(tool):.1f}, without {statistics.median(plain):.1f} s)"
        stages = [r for r in rows if r["kind"] == kind and r.get("how")]
        if stages:  # a click on the screen: from the last word to the click (alice/voice/on_screen.py)
            line += "; of that: " + ", ".join(  # a stage that took no time is not in the row
                f"{name} {statistics.median(r[k] if _number(r.get(k)) else 0.0 for r in stages):.1f} s"
                for k, name in STAGES)
            rules = sum(r.get("how") == "rules" for r in stages)
            line += f" ({rules} of {len(stages)} without asking a model)"
        lines.append(line)
    return "\n".join(lines)


def _one_model(row: dict[str, Any]) -> bool:
    return row.get("via") == "one-model" or str(row.get("model") or "").startswith("one-model ")


# What a Live request waits for, in the order it happens (alice/telemetry/request.py): the value, or the difference of two
LIVE_STAGES = (("upload_ms", "", "last word to the upload"), ("stt_ms", "", "speech to text"),
               ("decided_ms", "", "live voice model's choice"), ("route_ms", "", "choosing the model"),
               ("token_at", "model_at", "model's first data"), ("see_act_ms", "", "each look to the click it led to"))
LIVE_MOMENTS = (("tool_at", "first step"), ("input_at", "first click or key"), ("words_at", "first words"), ("end_at", "whole request"))


def live_summary(days: float = 7) -> str:
    """The Live bar's requests (#1584): where the time from the last word goes, as median and slowest 10%, each over the
    requests it happened in. "" if there are none."""
    rows = [r for r in load(days) if r["kind"] == "bar" and isinstance(r.get("via"), str)]
    if not rows:
        return ""
    count = {via: sum(r["via"] == via for r in rows) for via in dict.fromkeys(r["via"] for r in rows)}
    lines = [f"Live bar: {len(rows)} requests (" + ", ".join(f"{n} {via}" for via, n in count.items()) + ")"]

    def add(name: str, values: list[float]) -> None:
        if values:
            lines.append(f"  {name}: median {statistics.median(values) / 1000:.2f} s, slowest 10% above "
                         f"{_p(values, 90) / 1000:.2f} s ({len(values)})")

    for key, since, name in LIVE_STAGES:
        add(name, [r[key] - (r[since] if since else 0) for r in rows if _number(r.get(key)) and (not since or _number(r.get(since)))])
    asked = [r for r in rows if _number(r.get("token_at")) and _number(r.get("model_at"))]
    ready = [r for r in asked if r.get("warm")]
    if ready and len(ready) < len(asked):  # what opening the connection while the user talks brings (#1600)
        for name, some in (("connection ready", ready), ("connection not ready", [r for r in asked if not r.get("warm")])):
            add(f"  {name}", [r["token_at"] - r["model_at"] for r in some])
    lines.append("  from the last word to:")
    for key, name in LIVE_MOMENTS:
        add("  " + name, [r[key] for r in rows if _number(r.get(key))])
    return "\n".join(lines)


def weekly_report(now: float | None = None) -> str:
    """Weekly summary (for the core's notification); returns "" if not time yet or no records."""
    now = now or time.time()
    marker = log_path().with_name("latency-report.json")
    try:
        last = float(json.loads(marker.read_text(encoding="utf-8")).get("last", 0))
    except (OSError, ValueError, AttributeError, TypeError):  # TypeError: {"last": null} or a list
        last = 0.0
    if not last:  # first startup: let a week accumulate
        try:
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.write_text(json.dumps({"last": now}), encoding="utf-8")
        except OSError:
            pass  # the marker is retried on the next start
        return ""
    if now - last < 7 * 86400:
        return ""
    text = summary(7)
    try:
        marker.write_text(json.dumps({"last": now}), encoding="utf-8")
    except OSError:
        pass  # report again next time
    return text
