"""`alice eval`: a test set built from real conversations. Save the sentences ALICE talks nonsense to, replay them
after every change, and see whether they got fixed or broke.

~/.alice/evals.toml:

  [[case]]
  say = "F-16 ile F-15 arasındaki fark ne"
  expect = "motor"                 # must appear in the reply (regex, case-insensitive)
  forbid = "bilmiyorum|emin değilim"
  expect_tools = ["web_search"]    # at least one of these must be called
  forbid_tools = ["run_command"]
  role = "brain"                   # brain (default) | voice | fast or "provider:model"

Cases run in "ask" mode and every confirmation question is automatically declined: ALICE reads and researches (web, file
reading), but tools that change something, touch the screen or send messages do NOT run; the tool it chose is still
recorded (so you can see whether it picked the right one). Test conversations are not written to memory. Results
are written to ~/.alice/eval-results.json; the next run is compared with the previous one.

  alice eval                       run all
  alice eval --only f16            those with "f16" in the name or sentence
  alice eval --add "cümle"         new case (fill in the expectations in the file)
  alice eval --from-log 20         add the last 20 sentences from voice.log as case drafts
  alice eval --feedback            answers you didn't like (voice "bu cevap kötüydü", or 👎 in the app)

Every answer you didn't like (feedback tool or 👎 in the app) is written to ~/.alice/feedback.jsonl, and the request,
the bad answer and your note are added here as a case; once you fill in expect/forbid, it is tried on every run.
"""

from __future__ import annotations

import json
import re
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from alice.i18n import _
from alice.config import alice_home


@dataclass
class Case:
    say: str
    expect: str = ""
    forbid: str = ""
    expect_tools: list[str] = field(default_factory=list)
    forbid_tools: list[str] = field(default_factory=list)
    role: str = "brain"
    name: str = ""

    @property
    def label(self) -> str:
        return self.name or self.say[:50]


@dataclass
class Outcome:
    case: Case
    passed: bool
    reply: str
    tools: list[str]
    reasons: list[str]
    seconds: float
    model: str = ""


def evals_path() -> Path:
    return alice_home() / "evals.toml"


def results_path() -> Path:
    return alice_home() / "eval-results.json"


def load_cases(path: Path | None = None) -> list[Case]:
    path = path or evals_path()
    if not path.is_file():
        return []
    import tomllib

    data = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    out = []
    for raw in data.get("case", []) or []:
        if not isinstance(raw, dict) or not str(raw.get("say", "")).strip():
            continue
        out.append(Case(str(raw["say"]).strip(), str(raw.get("expect", "")), str(raw.get("forbid", "")),
                        [str(t) for t in raw.get("expect_tools", []) or []],
                        [str(t) for t in raw.get("forbid_tools", []) or []], str(raw.get("role", "brain") or "brain"),
                        str(raw.get("name", ""))))
    return out


def _toml_str(s: str) -> str:
    return json.dumps(s, ensure_ascii=False)  # a JSON string is a valid TOML basic string


def add_cases(sayings: list[str], note: str = "", path: Path | None = None) -> int:
    path = path or evals_path()
    have = {c.say for c in load_cases(path)}
    new = [s for s in dict.fromkeys(x.strip() for x in sayings) if s and s not in have]
    if not new:
        return 0
    path.parent.mkdir(parents=True, exist_ok=True)
    chunks = []
    for s in new:
        chunks.append(f"\n[[case]]\nsay = {_toml_str(s)}\n"
                      + (f"# {note}\n" if note else "")
                      + ('expect = ""          # must appear in the answer (regex)\n'
                        'forbid = ""\n'
                        "expect_tools = []\n"
                        "forbid_tools = []\n"))
    with path.open("a", encoding="utf-8") as f:
        if not path.stat().st_size:
            f.write("# ALICE test set (alice eval). Details: alice/evals.py\n")
        f.write("".join(chunks))
    return len(new)


def feedback_path() -> Path:
    return alice_home() / "feedback.jsonl"


def record_feedback(say: str, reply: str, note: str = "", source: str = "", path: Path | None = None) -> bool:
    """Save a disliked answer: a line in feedback.jsonl and a case in evals.toml (skipped if the same request exists).
    Returns: whether a new case was added."""
    say, reply, note = (say or "").strip(), (reply or "").strip(), (note or "").strip()
    try:
        # A first 👎 before anything else created ALICE's folder was dropped silently.
        feedback_path().parent.mkdir(parents=True, exist_ok=True)
        with feedback_path().open("a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": time.time(), "say": say, "reply": reply, "note": note, "source": source},
                               ensure_ascii=False) + "\n")
    except OSError:
        pass  # feedback logging must not break the conversation
    if not say:
        return False
    one_line = lambda s: " ".join(s.split())[:300]  # noqa: E731
    comment = _("disliked ({source}): {reply}", source=source or "?", reply=one_line(reply)) + (_(" | note: {note}", note=one_line(note)) if note else "")
    return add_cases([say], note=comment, path=path) > 0


def recent_feedback(n: int = 20) -> list[dict[str, Any]]:
    try:
        lines = feedback_path().read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out = []
    for line in lines[-n:]:
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


# Turkish markers are kept so `alice eval --from-log` still reads logs written before the English switch.
_LOG_RX = [re.compile(r"live \[[^\]]*\] (?:duyulan|heard): (.*?) \|(?: cevap:| answer:)"),
           re.compile(r"(?:duyulan|heard) \[[^\]]*\](?: \((?:doğrudan|direct)\))?: (.*)$")]


def sayings_from_log(n: int = 20) -> list[str]:
    path = alice_home() / "voice.log"
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    out: list[str] = []
    for line in reversed(lines):
        if "gürültü sayıldı" in line or "counted as noise" in line:  # old Turkish marker stays readable
            continue
        for rx in _LOG_RX:
            m = rx.search(line)
            if m and len(m.group(1).split()) >= 2:
                out.append(m.group(1).strip())
                break
        if len(out) >= n:
            break
    return list(reversed(out))


def check(case: Case, reply: str, tools: list[str]) -> list[str]:
    reasons = []
    if case.expect and not re.search(case.expect, reply, re.I):
        reasons.append(_("not in the answer: {expect}", expect=case.expect))
    if case.forbid and re.search(case.forbid, reply, re.I):
        reasons.append(_("must not be in the answer: {forbid}", forbid=case.forbid))
    if case.expect_tools and not any(t in tools for t in case.expect_tools):
        reasons.append(_("expected tool not called: {tools}", tools="/".join(case.expect_tools)))
    bad = [t for t in case.forbid_tools if t in tools]
    if bad:
        reasons.append(_("forbidden tool called: {tools}", tools=", ".join(bad)))
    if not reply.strip():
        reasons.append(_("empty answer"))
    return reasons


class _RecUI:
    def __init__(self):
        self.tools: list[str] = []
        self.models: list[str] = []

    def __getattr__(self, name: str):
        return lambda *a, **k: None

    def tool_start(self, call_id: str, name: str, summary: str) -> None:
        self.tools.append(name)

    def stream_end(self, text: str, source: str) -> None:
        if source:
            self.models.append(source)

    def ask_permission(self, name: str, summary: str, risk: str) -> str:
        self.tools.append(name)  # counts as the chosen tool, but does not run
        return "n"


def run_case(case: Case, make_agent) -> Outcome:
    """make_agent() -> an Agent with its conversation reset (in "ask" mode, without memory)."""
    agent = make_agent()
    ui = _RecUI()
    agent.ui = ui
    if case.role:
        agent.role = case.role
    t0 = time.monotonic()
    try:
        reply = agent.run_turn(case.say, max_steps=12) or ""
    except Exception as e:  # noqa: BLE001 - even if one case crashes, let the set continue
        reply = _("ERROR {kind}: {error}", kind=type(e).__name__, error=e)
    reasons = check(case, reply, ui.tools)
    return Outcome(case, not reasons, reply, ui.tools, reasons, time.monotonic() - t0, ui.models[-1] if ui.models else "")


def save_results(outcomes: list[Outcome]) -> dict[str, Any]:
    """Write the results; return comparison with the previous run: {'before': n, 'fixed': [...], 'broken': [...]}."""
    path = results_path()
    try:
        prev = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        prev = {}
    prev_cases = {c["say"]: c["passed"] for c in (prev.get("cases") or [])}
    now = {"ts": time.time(), "passed": sum(o.passed for o in outcomes), "total": len(outcomes),
           "cases": [{"say": o.case.say, "passed": o.passed, "reasons": o.reasons, "tools": o.tools, "model": o.model,
                      "reply": o.reply[:600], "seconds": round(o.seconds, 1)} for o in outcomes]}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(now, ensure_ascii=False, indent=1), encoding="utf-8")
    fixed = [o.case.label for o in outcomes if o.passed and prev_cases.get(o.case.say) is False]
    broken = [o.case.label for o in outcomes if not o.passed and prev_cases.get(o.case.say) is True]
    return {"before": prev.get("passed"), "before_total": prev.get("total"), "fixed": fixed, "broken": broken}


def run_all(cases: list[Case], on_case=lambda i, o: None, stop=lambda: False, cfg: Any = None) -> list[Outcome]:
    """Play the cases in order in "ask" mode with a memoryless agent (CLI and app share this path)."""
    from pathlib import Path as _P

    from alice.cli import build
    from alice.config import load_config
    from alice.tools import cleanup

    import copy

    cfg = copy.copy(cfg or load_config())  # without the memory: what is asked here is no talk, and must not be written down as one
    cfg.data = {**cfg.data, "memory": {**(cfg.data.get("memory") or {}), "enabled": False}}
    agent, _ui, ctx = build(cfg, _P.home(), "ask")
    base_role = agent.role

    def make_agent():
        agent.messages[:] = agent.messages[:1]
        agent.role = base_role
        return agent

    outcomes: list[Outcome] = []
    try:
        for i, c in enumerate(cases, 1):
            if stop():
                break
            o = run_case(c, make_agent)
            outcomes.append(o)
            on_case(i, o)
    finally:
        cleanup(ctx)
    return outcomes


def live_eval() -> int:
    """`alice eval --live`: evals/mind, which lies beside the package and not in it."""
    root = str(Path(__file__).resolve().parent.parent)
    if not (Path(root) / "evals" / "mind").is_dir():
        print(_("The list of requests isn't in this copy of ALICE. Run: alice update"))
        return 1
    if root not in sys.path:
        sys.path.insert(0, root)
    from evals.mind.__main__ import main

    return main(["--gemini"])


def eval_cmd(argv: list[str]) -> int:
    import argparse

    from rich.console import Console
    from rich.markup import escape

    console = Console()
    ap = argparse.ArgumentParser(prog="alice eval", description=_("Test set from real conversations (see alice/evals.py)"))
    ap.add_argument("--only", help=_("cases with this in their name or sentence"))
    ap.add_argument("--add", action="append", help=_("new case sentence (repeatable)"))
    ap.add_argument("--from-log", type=int, metavar="N", help=_("turn the last N sentences in voice.log into draft cases"))
    ap.add_argument("--feedback", action="store_true", help=_("show the answers you disliked recently"))
    ap.add_argument("--live", action="store_true", help=_("how well ALICE Live understands hard requests, with your own Gemini key (asks before it starts)"))
    a = ap.parse_args(argv)
    if a.live:
        return live_eval()
    if a.feedback:
        rows = recent_feedback(30)
        if not rows:
            console.print(_("no feedback. Say 'that answer was bad' or press 👎 under the answer in the app."))
            return 0
        for r in rows:
            when = time.strftime("%d.%m %H:%M", time.localtime(r.get("ts", 0)))
            console.print(f"[dim]{when} {escape(r.get('source', ''))}[/]  [bold]{escape(r.get('say', '') or '?')}[/]")
            console.print("   " + _("answer: {reply}", reply=escape(r.get("reply", "")[:200])))
            if r.get("note"):
                console.print("   " + _("note: {note}", note=escape(r["note"])))
        console.print("\n" + _("cases: {path} (fill in expect/forbid, then: alice eval)", path=evals_path()))
        return 0
    if a.add or a.from_log:
        sayings = list(a.add or []) + (sayings_from_log(a.from_log) if a.from_log else [])
        n = add_cases(sayings, _("from voice.log") if a.from_log else "")
        console.print(_("{n} cases added: {path} (fill in the expectations, then: alice eval)", n=n, path=evals_path()))
        return 0
    cases = load_cases()
    if a.only:
        q = a.only.lower()
        cases = [c for c in cases if q in c.say.lower() or q in c.name.lower()]
    if not cases:
        console.print(_("no cases. To add: alice eval --add \"sentence\" or alice eval --from-log 20 ({path})", path=evals_path()))
        return 1
    def show(i: int, o: Outcome) -> None:
        mark = "[green]" + _("passed") + "[/]" if o.passed else "[red]" + _("did not pass") + "[/]"
        console.print((f"{i:>2}. {mark} {escape(o.case.label)} [dim](" + _("{s} s, {model}, tools: {tools}", s=f"{o.seconds:.1f}", model=escape(o.model),
                      tools=escape(', '.join(o.tools) or '-')) + ")[/]"))
        for r in o.reasons:
            console.print(f"     [yellow]{escape(r)}[/]")
        if not o.passed:
            console.print("     [dim]" + _("answer: {reply}", reply=escape(o.reply[:200])) + "[/]")

    outcomes = run_all(cases, on_case=show)
    cmp = save_results(outcomes)
    passed = sum(o.passed for o in outcomes)
    line = "\n" + _("{passed}/{total} passed", passed=passed, total=len(outcomes))
    if cmp["before"] is not None:
        line += _(" (previous run: {before}/{total})", before=cmp["before"], total=cmp["before_total"])
    console.print(line)
    if cmp["fixed"]:
        console.print("[green]" + _("fixed:") + "[/] " + escape(", ".join(cmp["fixed"])))
    if cmp["broken"]:
        console.print("[red]" + _("broke:") + "[/] " + escape(", ".join(cmp["broken"])))
    return 0 if passed == len(outcomes) else 1
