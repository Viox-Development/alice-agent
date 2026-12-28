"""Start the macOS test jobs that never got a Mac again. "CI on macOS, once more" runs this after a red macOS run.

It starts the failed jobs of the run again only when all of this holds:

  * a part of the suite was cancelled without ever having a machine, and no job that is not green ran any test: the only
    other one is the check that sums the parts up, which fails with them;
  * it is still the newest run for its branch. Starting an older one again would cancel the newer one, as they share a
    concurrency group.

Reads GITHUB_EVENT_PATH (the finished run) and uses GITHUB_TOKEN (actions: write).
"""

from __future__ import annotations

import json
import os
import sys
import urllib.parse
import urllib.request
from typing import Any

PART = "test (macos-latest, py3.12, part "
RESULT = "test (macos-latest, py3.12)"  # runs on Linux and only says whether every part passed
ATTEMPTS = 3  # the first try included


def api(path: str, body: dict[str, Any] | None = None) -> Any:
    """One GitHub REST call for this repository; a body makes it a POST."""
    req = urllib.request.Request(
        f"{os.environ['GITHUB_API_URL']}/repos/{os.environ['GITHUB_REPOSITORY']}/{path}",
        data=None if body is None else json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}", "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        text = resp.read()
    return json.loads(text) if text.strip() else {}


def only_unstarted(jobs: list[dict[str, Any]]) -> bool:
    """At least one part never had a machine, and nothing else went wrong."""
    lost = 0
    for job in jobs:
        if job.get("conclusion") in ("success", "skipped") or job.get("name") == RESULT:
            continue
        if not str(job.get("name")).startswith(PART) or job.get("conclusion") != "cancelled" or job.get("runner_id") or job.get("steps"):
            return False
        lost += 1
    return lost > 0


def again(run: dict[str, Any], call=api) -> bool:
    """True when the jobs were started again."""
    if run.get("conclusion") != "failure" or int(run.get("run_attempt") or ATTEMPTS) >= ATTEMPTS:
        return False
    run_id = int(run["id"])
    jobs = call(f"actions/runs/{run_id}/jobs?filter=latest&per_page=100").get("jobs", [])
    if not only_unstarted(jobs):
        print("a job ran and failed, or none was left without a Mac: nothing is started again", flush=True)
        return False
    branch = urllib.parse.quote(str(run.get("head_branch") or ""), safe="")
    newest = call(f"actions/workflows/{int(run['workflow_id'])}/runs?branch={branch}&per_page=1").get("workflow_runs", [])
    if not newest or newest[0].get("id") != run_id:
        print("a newer run is there for this branch: nothing is started again", flush=True)
        return False
    call(f"actions/runs/{run_id}/rerun-failed-jobs", {})
    print(f"no Mac was free: started again, try {int(run['run_attempt']) + 1} of {ATTEMPTS}", flush=True)
    return True


def main() -> int:
    with open(os.environ["GITHUB_EVENT_PATH"], encoding="utf-8") as f:
        again(json.load(f)["workflow_run"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
