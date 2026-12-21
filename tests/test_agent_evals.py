"""The agent eval set (evals/): every task must fail as shipped and pass with its reference solution, and the runner
must record results and the council comparison. No real model is called here; the evals themselves are run by hand
(python -m evals), not in CI."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from evals import runner
from tests.conftest import FakeProvider, make_config, tool_call

TASKS = runner.load_tasks()


def _work(task: runner.Task, tmp_path: Path) -> Path:
    work = tmp_path / "work"
    shutil.copytree(task.root / "repo", work)
    return work


def _solve(task: runner.Task, work: Path) -> tuple[str, list[str]]:
    ref = task.root / "reference"
    if (ref / "files").is_dir():
        shutil.copytree(ref / "files", work, dirs_exist_ok=True)
    if (ref / "solve.py").is_file():
        subprocess.run([sys.executable, str(ref / "solve.py")], cwd=work, check=True)
    reply = (ref / "reply.txt").read_text(encoding="utf-8") if (ref / "reply.txt").is_file() else ""
    if "{" in reply:  # a clock task: the right answer depends on when it is asked
        now = datetime.now()
        reply = reply.format(now=now, tomorrow=now + timedelta(days=1), weekday=now.strftime("%A"),
                             tokyo=datetime.now(timezone(timedelta(hours=9))))
    tools = (ref / "tools.txt").read_text(encoding="utf-8").split() if (ref / "tools.txt").is_file() else []
    return reply, tools


def test_set_is_broad_enough():
    assert 10 <= len(TASKS) <= 20
    cats = {t.category for t in TASKS}
    assert {"bugfix", "tests", "refactor", "log-reading", "multi-file", "shell", "web"} <= cats
    for t in TASKS:
        assert (t.root / "reference").is_dir(), f"{t.id} has no reference solution"
        assert all(c.get("type") in runner.CHECKS for c in t.checks), t.id


@pytest.mark.parametrize("task", TASKS, ids=lambda t: t.id)
def test_task_fails_untouched(task, tmp_path):
    work = _work(task, tmp_path)
    checks = runner.run_checks(task, work, "", [])
    assert not all(c["ok"] for c in checks), f"{task.id} passes without any work"


@pytest.mark.parametrize("task", TASKS, ids=lambda t: t.id)
def test_reference_solution_passes(task, tmp_path, monkeypatch):
    if "git" in task.needs and shutil.which("git") is None:
        pytest.skip("git not installed")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "gitconfig"))
    work = _work(task, tmp_path)
    reply, tools = _solve(task, work)
    checks = runner.run_checks(task, work, reply, tools)
    assert all(c["ok"] for c in checks), [c for c in checks if not c["ok"]]


def test_checks(tmp_path):
    (tmp_path / "a.py").write_text("x = 1\nx = 2\n", encoding="utf-8")
    ok, _ = runner.check_file({"path": "*.py", "pattern": r"x =", "max_count": 1}, tmp_path, "", [])
    assert not ok
    ok, _ = runner.check_file({"path": "**/*.py", "pattern": r"\by\b", "absent": True}, tmp_path, "", [])
    assert ok
    assert runner.check_reply({"pattern": "rfc 9562"}, tmp_path, "It is RFC 9562.", [])[0]
    assert not runner.check_tool({"any": ["web_search"]}, tmp_path, "", ["read_file"])[0]
    ok, detail = runner.check_command({"run": "python -c \"print('hi')\"", "output": "^hi$"}, tmp_path, "", [])
    assert ok, detail


def test_clock_checks():
    now = datetime(2026, 12, 21, 14, 5)  # a Monday
    def hit(pattern, reply, **chk):
        import re
        return re.search(runner._dated(pattern, chk, now), reply, re.I) is not None
    assert hit("{time}", "Saat 14:05.") and hit("{time}", "14.01") and hit("{time}", "It's 2:05 PM")
    assert not hit("{time}", "Saat 11:05") and not hit("{time}", "It's 2:05") and not hit("{time}", "14:06")
    assert hit("{weekday}", "Bugün Pazartesi") and not hit("{weekday}", "Bugün Pazar")
    assert hit("{day}", "22 December", days=1) and not hit("{day}", "2022", days=1)
    ok, detail = runner.check_tool({"none": True}, Path(), "", ["run_command"])
    assert not ok and "run_command" in detail
    assert runner.check_tool({"none": True}, Path(), "", [])[0]


def test_live_task_runs_with_lives_prompt_and_the_goal_alone(tmp_path):
    """A clock question is only a test of Live if the model gets Live's prompt and the message line, and nothing that
    calls it an evaluation. A tool call fails it, even with the right answer."""
    from alice.providers.router import Router

    task = next(t for t in TASKS if t.id == "live-clock-local")
    seen = {}

    def model(name, messages, tools, **kw):
        seen["system"], seen["user"] = messages[0]["content"], messages[-1]["content"]
        now = datetime.now()
        return f"Saat {now:%H:%M}, {now:%A}, {(now + timedelta(days=1)).day}."

    cfg = make_config({"brain": ["a:m"], "fast": ["a:m"], "vision": ["a:m"]})
    fake = FakeProvider("a", model)
    router = Router(cfg, provider_factory=lambda pc: fake, usage_path=tmp_path / "usage.json")
    row = runner.run_task(task, cfg, router, runner.Meter(router), runner.Settings(), log=lambda s: None)
    assert row["passed"], row
    assert "This is ALICE Live" in seen["system"] and "with no tool call" in seen["system"]
    assert seen["user"].startswith("Saat kaç") and "[saat " in seen["user"]


def test_parse_chains():
    assert runner.parse_chains("a:x, b:y", ["council=c:z"]) == {"*": ["a:x", "b:y"], "council": ["c:z"]}
    with pytest.raises(SystemExit):
        runner.parse_chains("nocolon", None)


HALF = (TASKS[0].root.parent / "fix-pagination" / "repo" / "pager.py").read_text(encoding="utf-8").replace(
    "start = page * per_page", "start = (page - 1) * per_page")
FULL = HALF.replace("return len(items) // per_page", "return -(-len(items) // per_page)")
CRITIC = ('Sorun var.\n```json\n{"vote": "reject", "reason": "page_count", "findings": [{"severity": "major", '
          '"title": "page_count rounds down", "evidence": "pager.py", "fix": "round up"}]}\n```')
VERIFIER = ('Doğru.\n```json\n{"checks": [{"id": "F1", "status": "confirmed", "note": "test fails"}], '
            '"vote": "reject", "reason": "test fails"}\n```')


def fake_model(model, messages, tools, **kw):
    last = next(m["content"] for m in reversed(messages) if m["role"] == "user" and isinstance(m["content"], str))
    if "# Review council" in messages[0]["content"]:
        return VERIFIER if "The other roles' findings" in last else CRITIC
    start = max(i for i, m in enumerate(messages) if m["role"] == "user")
    done = sum(1 for m in messages[start:] if m["role"] == "tool")
    content = FULL if "review council" in last else HALF  # the first attempt fixes only one of the two bugs
    if done == 0:
        return tool_call("read_file", {"path": "pager.py"}, f"r{len(messages)}")
    if done == 1:
        return tool_call("write_file", {"path": "pager.py", "content": content}, f"w{len(messages)}")
    return "Fixed pager.py."


def test_runner_end_to_end_with_council(tmp_path, monkeypatch):
    """Plain run fails (one bug left), the council finds it, the fix turn makes the task pass."""
    from alice.providers.router import Router

    cfg = make_config({"brain": ["a:m"], "fast": ["a:m"], "vision": ["a:m"]})
    fake = FakeProvider("a", fake_model)
    router = Router(cfg, provider_factory=lambda pc: fake, usage_path=tmp_path / "usage.json")
    runner.restrict_models(router, {"*": ["a:m"]})
    meter = runner.Meter(router)
    task = next(t for t in TASKS if t.id == "fix-pagination")
    out = tmp_path / "out"
    rows = [runner.run_task(task, cfg, router, meter, runner.Settings(council=c, transcripts=out), log=lambda s: None)
            for c in (False, True)]
    plain, council = rows
    assert not plain["passed"] and plain["steps"] == 3 and plain["tool_calls"] == 2
    assert plain["tokens_in"] == 30 and plain["council_tokens"] == 0
    assert council["council_review"]["blocking"] and council["council_review"]["fix_round"]
    assert council["passed"], council["checks"]
    assert council["council_calls"] >= 2 and council["council_tokens"] > 0
    assert (out / "fix-pagination-council.json").is_file()
    md = runner.scoreboard({"meta": {"started": "now", "models": "a:m", "tasks": 1, "mode": "auto",
                                     "alice_version": "x", "commit": "", "python": "3", "platform": "test"},
                            "runs": rows})
    assert "Does the council help?" in md and "Passed only with the council: fix-pagination" in md
    json.dumps(rows)  # results must be JSON-serialisable


def test_run_without_any_model_answer_is_not_a_failure(tmp_path):
    """Quota used up: the run is marked no_model and left out of the pass rate instead of counting as a failure."""
    from alice.providers.openai_compat import ProviderError
    from alice.providers.router import Router

    cfg = make_config({"brain": ["a:m"], "fast": ["a:m"], "vision": ["a:m"]})
    fake = FakeProvider("a", lambda *a, **k: ProviderError("quota", "429 quota exceeded"))
    router = Router(cfg, provider_factory=lambda pc: fake, usage_path=tmp_path / "usage.json", max_wait=0)
    runner.restrict_models(router, {"*": ["a:m"]})
    task = next(t for t in TASKS if t.id == "log-top-error")
    row = runner.run_task(task, cfg, router, runner.Meter(router), runner.Settings(), log=lambda s: None)
    assert row["no_model"] and not row["passed"] and row["failed_calls"] >= 1 and row["outages"] >= 1
    assert runner.summarize([row]) == {"runs": 0, "no_model": 1}
    md = runner.scoreboard({"meta": {"started": "now", "models": "a:m", "tasks": 1, "mode": "auto",
                                     "alice_version": "x", "commit": "", "python": "3", "platform": "test"},
                            "runs": [row]})
    assert "got no answer from any model" in md and "## Failures" not in md


# ---------------------------------------------------------------- alice eval: run_all (alice/evals.py, #571)
def _eval_model(model, messages, tools, **kw):
    """Answers by the case sentence; "write" asks for write_file first, then answers after the (denied) tool result;
    "crash" raises."""
    last = next(m["content"] for m in reversed(messages) if m["role"] == "user" and isinstance(m["content"], str))
    if "time" in last:
        return "It is 14:05."
    if "write" in last:
        if messages[-1]["role"] == "tool":
            return "I did not write the file."
        return tool_call("write_file", {"path": "note.txt", "content": "hi"}, "w1")
    if "crash" in last:
        raise RuntimeError("fake crash")  # a bug, not a provider error: run_case catches it
    return "Sorry, I can't help with that."


@pytest.fixture
def eval_env(tmp_path, monkeypatch):
    """run_all builds a CLI agent in the home folder: give it a fake home and a router whose only provider is fake."""
    from alice import cli
    from alice.providers.router import Router

    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    fake = FakeProvider("a", _eval_model)
    monkeypatch.setattr(cli, "Router", lambda cfg, **kw: Router(cfg, provider_factory=lambda pc: fake, **kw))
    cfg = make_config({"brain": ["a:m"], "fast": ["a:m"], "vision": ["a:m"]}, stream=False)
    return cfg, fake, home


EVAL_CASES = [
    ("What time is it?", {"expect": r"\d\d:\d\d", "name": "time"}),
    ("Please write note.txt", {"expect_tools": ["write_file"], "forbid": "sorry", "role": "fast"}),
    ("Can you book a flight?", {"forbid": "sorry", "name": "refuses"}),
]


def _cases():
    from alice import evals

    return [evals.Case(say=say, **kw) for say, kw in EVAL_CASES]


def test_run_all_plays_every_case_with_a_fresh_memoryless_agent(eval_env):
    from alice import evals

    cfg, fake, home = eval_env
    seen = []
    outcomes = evals.run_all(_cases(), on_case=lambda i, o: seen.append((i, o.case.label, o.passed)), cfg=cfg)
    assert [o.passed for o in outcomes] == [True, True, False]
    assert seen == [(1, "time", True), (2, "Please write note.txt", True), (3, "refuses", False)]
    time_case, write_case, refused = outcomes
    assert time_case.reply == "It is 14:05." and time_case.tools == [] and time_case.reasons == []
    # "ask" mode: the write is asked about, counted as the chosen tool and refused, so nothing is written.
    assert write_case.tools == ["write_file"] and write_case.reply == "I did not write the file."
    assert not (home / "note.txt").exists()
    assert refused.reasons == ["must not be in the answer: sorry"]
    assert all(o.seconds >= 0 for o in outcomes)
    # Each case starts from the system prompt alone: no earlier case's sentence reaches the model.
    for call in fake.calls:
        users = [m["content"] for m in call["messages"] if m["role"] == "user" and isinstance(m["content"], str)]
        assert len({say for say, _kw in EVAL_CASES if any(say in u for u in users)}) == 1


def test_run_all_stops_when_asked_and_skips_the_rest(eval_env):
    from alice import evals

    cfg, fake, _home = eval_env
    seen = []
    outcomes = evals.run_all(_cases(), on_case=lambda i, o: seen.append(i), stop=lambda: len(seen) >= 1, cfg=cfg)
    assert [o.case.label for o in outcomes] == ["time"] and seen == [1]
    assert all("time" in c["messages"][-1]["content"] for c in fake.calls)  # the later cases never reached the model


def test_run_all_keeps_going_after_a_case_that_errors(eval_env):
    from alice import evals

    cfg, _fake, _home = eval_env
    cases = [evals.Case(say="crash now", expect="ok"), evals.Case(say="What time is it?", expect=r"14")]
    first, second = evals.run_all(cases, cfg=cfg)
    assert not first.passed and first.reply == "ERROR RuntimeError: fake crash"
    assert second.passed and second.reply == "It is 14:05."


def test_run_all_cleans_up_even_when_the_callback_fails(eval_env, monkeypatch):
    from alice import evals
    from alice import tools as alice_tools

    cfg, _fake, _home = eval_env
    cleaned = []
    monkeypatch.setattr(alice_tools, "cleanup", lambda ctx: cleaned.append(ctx))

    def boom(i, o):
        raise RuntimeError("callback broke")

    with pytest.raises(RuntimeError, match="callback broke"):
        evals.run_all(_cases(), on_case=boom, cfg=cfg)
    assert len(cleaned) == 1
