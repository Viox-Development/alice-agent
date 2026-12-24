"""Hard requests to ALICE Live, and whether she understood them.

    python -m evals.mind                 # what can be told without a model: a minute, no key
    python -m evals.mind --gemini        # the real model with your own Gemini key: about five minutes
    python -m evals.mind --gemini --tools both --times 3     # the 22 tools of ALICE Live against the 13 of [live] short_tools

`--gemini` doesn't touch the mouse, the keyboard or any window, and sends nothing of your screen or your words: the requests and the
windows are made up. The key is read where ALICE reads it and is never printed.
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Any

from alice import leave
from evals.mind.cases import CASES, KINDS, Hard

RESULTS = Path(__file__).resolve().parents[1] / "results" / "mind"
BESIDE = 3  # sessions at once
EACH = 0.03  # USD for one request at Google's prices of December 2026, rather too much than too little


def keep_key(cfg: Any) -> str:
    env = (((cfg.data.get("providers") or {}).get("gemini") or {}).get("api_key_env")) or "GEMINI_API_KEY"
    return os.environ.get(str(env), "")


def real(args: argparse.Namespace) -> int:
    from alice.config import load_config

    try:  # the keys are in ~/.alice/.env
        mine = load_config()
    except Exception as e:  # noqa: BLE001 - whatever is wrong with it, said without its content
        print(f"ALICE's settings could not be read ({type(e).__name__}).")
        return 2
    key = keep_key(mine)
    if not key:
        print("No Gemini key found where ALICE looks for it (Settings > Model keys and accounts).")
        return 2
    from evals.mind.live import WAYS, Asker, Ran, ask, with_tools, without

    chosen = args.way or (["now"] if args.tools == "both" else None)
    ways = with_tools([w for w in WAYS if not chosen or w.name in chosen], args.tools)
    if not ways:
        print("The way \"before\" has only its own list of tools: choose \"now\" or \"now+low\".")
        return 2
    cases = [c for c in CASES if not args.only or c.id in args.only or c.kind in args.only]
    n = len(ways) * len(cases) * args.times
    print(f"{len(cases)} hard requests, asked in {len(ways)} ways: {n} short sessions, about {max(1, round(n * 7 / BESIDE / 60))} minutes.\n"
          f"Nothing on this computer is clicked or shown to Google. With a paid key it costs at most about {n * EACH:.1f} USD, a free key pays nothing.")
    if not args.yes and input("Start? [y/N] ").strip().lower() not in ("y", "yes", "e", "evet"):
        return 1

    from evals.screen.live import Nobody, own_home

    models = args.model or ["gemini-live-1", "gemini-4-live"]
    router_cfg = mine
    home = own_home()  # her memory, chats and logs of this run stay out of yours
    from alice.app.server import AppState
    from alice.config import DEFAULT_CONFIG_TOML, Config, tomllib
    from alice.providers.router import Router
    from alice.voice.live import URL

    data = tomllib.loads(DEFAULT_CONFIG_TOML)
    data["live"]["one_model"] = True
    data["providers"] = {**data.get("providers", {}), "gemini": (mine.data.get("providers") or {}).get("gemini") or data["providers"]["gemini"]}
    cfg = Config(data)
    app = AppState(cfg, home, "auto", provider_factory=lambda pc: Nobody())
    asker = Asker(cfg, app.live_chat().agent, Router(router_cfg))
    asker.agent.router.newest = asker.router.newest  # so that `think` is offered as in use

    def connect() -> Any:
        from websockets.sync.client import connect as dial

        return dial(URL.format(key=key), open_timeout=10, max_size=None)

    def one(way: Any, hard: Hard, model: str, seed: int) -> Ran:
        for turn in range(4):
            try:
                return ask(asker, way, model, hard.case(seed), connect)
            except Exception as e:  # noqa: BLE001 - told in the report, without the key
                why = without(key, f"{type(e).__name__}: {e}")[:200]
                if turn < 3 and any(w in why.lower() for w in ("429", "quota", "rate limit", "exhausted", "1011", "503", "unavailable")):
                    time.sleep(20 * (turn + 1))
                    continue
                return Ran(why=why)
        return Ran(why="?")

    used, rows = "", {}
    for model in models:
        trial = one(ways[-1], cases[0], model, args.seed)
        if trial.why:
            print(f"{model}: {trial.why}")
            continue
        used = model
        break
    if not used:
        return 2
    print(f"Model: {used}")
    began, left = time.monotonic(), n
    with ThreadPoolExecutor(BESIDE) as pool:
        jobs = {(w.name, c.id, t): pool.submit(one, w, c, used, args.seed + t) for t in range(args.times) for c in cases for w in ways}
        for k, f in jobs.items():
            rows[k] = f.result()
            left -= 1
            print(f"\r{left} left ", end="", flush=True)
    print(f"\rdone in {time.monotonic() - began:.0f} s   \n")
    text = report(ways, cases, rows, args.times)
    print(text)
    out = RESULTS / f"{datetime.now():%Y%m%d-%H%M%S}"
    out.mkdir(parents=True, exist_ok=True)
    (out / "report.txt").write_text(f"{used}\n{text}\n", encoding="utf-8")
    (out / "results.json").write_text(json.dumps([{"way": w, "case": c, "time": t, **vars(r)} for (w, c, t), r in rows.items()], ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\nAll of it: {out}")
    return 0


def report(ways: list[Any], cases: list[Hard], rows: dict[Any, Any], times: int) -> str:
    def of(way: Any, some: list[Hard]) -> list[Any]:
        return [rows[way.name, c.id, t] for c in some for t in range(times) if not rows[way.name, c.id, t].why]
    wide = 28
    out = [" " * wide + "".join(f"{w.name:>10}" for w in ways)]
    out.append(f"{'understood and done':{wide}}" + "".join(f"{sum(r.done for r in of(w, cases))}/{len(of(w, cases))}".rjust(10) for w in ways))
    for kind, name in KINDS.items():
        some = [c for c in cases if c.kind == kind]
        if some:
            out.append(f"  {name:{wide - 2}}" + "".join(f"{sum(r.done for r in of(w, some))}/{len(of(w, some))}".rjust(10) for w in ways))

    def middle(w: Any, what: str) -> str:
        vals = [getattr(r, what) for r in of(w, cases) if getattr(r, what)]
        return f"{statistics.median(vals):.1f}" if vals else "-"
    for what, name in (("first", "s to the first step"), ("end", "s to the end"), ("steps", "steps")):
        out.append(f"{name:{wide}}" + "".join(middle(w, what).rjust(10) for w in ways))
    out.append(f"{'USD, at paid prices':{wide}}" + "".join(f"{sum(r.usd for r in of(w, cases)):.2f}".rjust(10) for w in ways))
    lost = [r.why for r in rows.values() if r.why]
    if lost:
        out.append(f"{len(lost)} could not be tried, the first because: {lost[0]}")
    return "\n".join(out + ["", lists(ways, cases, rows, times), advice(ways, cases, rows, times)]).rstrip()


def lists(ways: list[Any], cases: list[Hard], rows: dict[Any, Any], times: int) -> str:
    """The full list of tools against the short one, request by request: where they differ, and what was called."""
    out = []
    for w, s in ((w, s) for w in ways for s in ways if s.name == f"{w.name}/13"):
        apart = 0
        for c in cases:
            both = [[r for t in range(times) if not (r := rows[x.name, c.id, t]).why] for x in (w, s)]
            if not all(both):
                continue
            (full, few), (n, m) = ([sum(r.done for r in b) for b in both], [len(b) for b in both])
            if full * m == few * n:
                continue
            if c.apart:
                apart += 1
                continue
            used = [", ".join(dict.fromkeys(line.split(" ", 1)[0] for r in b for line in r.log)) or "nothing" for b in both]
            out.append(f"  {c.id}: {full}/{n} with 22 tools ({used[0]}), {few}/{m} with 13 ({used[1]})")
        if apart:
            out.append(f"  and {apart} that are kept apart")
        out.insert(0, "Not the same with both lists:" if out else "Every request came out the same with both lists of tools.")
    return "\n".join([*out, ""]) if out else ""


def advice(ways: list[Any], cases: list[Hard], rows: dict[Any, Any], times: int) -> str:
    """What the numbers say about the one thing that is the user's to set: thinking."""
    by = {w.name: w for w in ways}
    if "now" not in by or "now+low" not in by:
        return ""

    def sums(name: str) -> tuple[int, float]:
        some = [rows[name, c.id, t] for c in cases for t in range(times) if not (rows["now", c.id, t].why or rows["now+low", c.id, t].why)]
        return sum(r.done for r in some), statistics.median([r.first for r in some] or [0.0])
    (quick, first), (slow, later) = sums("now"), sums("now+low")
    if slow - quick >= 2 and later - first <= 1.0:
        return f"Thinking pays off: {slow - quick} more done, {max(0.0, later - first):.1f} s later. Turn it on: alice config set live.one_model_thinking low"
    return f"Thinking doesn't pay off here ({slow - quick:+d} done, {later - first:+.1f} s to the first step): leave it as it is."


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m evals.mind", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--gemini", action="store_true", help="the real model, with your own key")
    ap.add_argument("--yes", action="store_true", help="don't ask before it starts")
    ap.add_argument("--way", action="append", choices=["before", "now", "now+low"])
    ap.add_argument("--tools", choices=["long", "short", "both"], default="long",
                    help="the 22 tools of ALICE Live, the 13 of [live] short_tools, or both side by side")
    ap.add_argument("--only", action="append", metavar="REQUEST_OR_KIND")
    ap.add_argument("--model", action="append", help="default: gemini-live-1, and gemini-4-live when that one doesn't answer")
    ap.add_argument("--seed", type=int, default=1, help="which names, values and places")
    ap.add_argument("--times", type=int, default=1, help="how often each is asked, each time with other names")
    ap.add_argument("--list", action="store_true")
    args = ap.parse_args(argv)
    if args.list:
        for c in CASES:
            if not c.apart:
                print(f"{c.id:24}{KINDS[c.kind]:28}{c.case(args.seed).say}")
        print(f"and {sum(c.apart for c in CASES)} that are kept apart")
        return 0
    if args.gemini:
        return real(args)
    from evals.mind import memory

    print(memory.report(memory.run()))
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    code = main()
    sys.stdout.flush()
    leave.at_once(code)  # ALICE's own threads don't end by themselves
