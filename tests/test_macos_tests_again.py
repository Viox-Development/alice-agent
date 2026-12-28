"""A macOS test job that never got a Mac is started again, and one that ran and failed never is
(.github/scripts/macos_tests_again.py)."""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
RUN = {"id": 7, "workflow_id": 3, "head_branch": "fix/a b", "conclusion": "failure", "run_attempt": 1}


def _script():
    path = ROOT / ".github" / "scripts" / "macos_tests_again.py"
    spec = importlib.util.spec_from_file_location("macos_tests_again", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def part(n, conclusion="success", runner=5, steps=6):
    return {"name": f"test (macos-latest, py3.12, part {n}/2)", "conclusion": conclusion, "runner_id": runner,
            "steps": [{}] * steps}


LOST = part(2, "cancelled", runner=0, steps=0)
SUMMED = {"name": "test (macos-latest, py3.12)", "conclusion": "failure", "runner_id": 9, "steps": [{}]}


def started(jobs, run=RUN, newest=7):
    posted = []

    def call(path, body=None):
        if body is not None:
            posted.append(path)
            return {}
        if "/jobs?" in path:
            return {"jobs": jobs}
        assert path == "actions/workflows/3/runs?branch=fix%2Fa%20b&per_page=1"
        return {"workflow_runs": [{"id": newest}]}

    assert _script().again(run, call) == bool(posted)
    return posted


def test_a_job_without_a_mac_is_started_again():
    assert started([part(1), LOST, SUMMED]) == ["actions/runs/7/rerun-failed-jobs"]


@pytest.mark.parametrize("other", [
    part(1, "failure"),  # a test failed
    part(1, "timed_out"),
    part(1, "cancelled"),  # cancelled while it ran
    {"name": "does this need macOS", "conclusion": "failure", "runner_id": 4, "steps": [{}]},
])
def test_nothing_that_ran_is_started_again(other):
    assert started([other, LOST, SUMMED]) == []


def test_without_a_lost_job_or_past_the_limit_or_with_a_newer_run_nothing_happens():
    assert started([part(1), part(2), SUMMED]) == []
    assert started([LOST, SUMMED], run={**RUN, "run_attempt": 3}) == []
    assert started([LOST, SUMMED], run={**RUN, "conclusion": "cancelled"}) == []
    assert started([LOST, SUMMED], newest=8) == []  # it would cancel the newer one


def test_the_workflow_watches_the_macos_tests_with_no_more_rights_than_it_needs():
    flow = (ROOT / ".github/workflows/macos-tests-again.yml").read_text(encoding="utf-8")
    watched = (ROOT / ".github/workflows/ci-macos.yml").read_text(encoding="utf-8")
    assert 'workflows: ["CI on macOS"]' in flow and watched.startswith("name: CI on macOS\n")
    assert re.findall(r"^\s+([\w-]+): write", flow, re.M) == ["actions"]
    assert "run_attempt < 3" in flow and _script().ATTEMPTS == 3
    script = _script()
    assert f"name: {script.RESULT}\n" in watched and f"name: {script.PART}${{{{ matrix.shard }}}})\n" in watched
