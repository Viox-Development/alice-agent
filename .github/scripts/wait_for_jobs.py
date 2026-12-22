"""Wait for other jobs of this run and fail unless they all passed.

A required check that stands for several parallel jobs used to be a job of its own with `needs:` on them. That job is
only queued once the last part ends, and with several pull requests open the queue was up to 10 minutes long, so each
PR waited in it once more for a job of 5 seconds. Now one of the parts carries the required name: it runs its own
share of the tests and then waits here for the others.

    python .github/scripts/wait_for_jobs.py "test (windows-latest, py3.12, part 2/3)" ...

Reads the jobs of GITHUB_RUN_ID with GITHUB_TOKEN (permission actions: read). The latest attempt of each job counts, so
"Re-run failed jobs" works. The job's own timeout-minutes ends a wait that never does.
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request

POLL_SECONDS = 15  # GITHUB_TOKEN may ask 1000 times an hour for the whole repository


def jobs_of_run() -> dict[str, str | None]:
    """name -> conclusion (None while the job waits or runs), the latest attempt of each job."""
    url = (f"{os.environ['GITHUB_API_URL']}/repos/{os.environ['GITHUB_REPOSITORY']}/actions/runs/"
           f"{os.environ['GITHUB_RUN_ID']}/jobs?filter=latest&per_page=100")
    req = urllib.request.Request(url, headers={
        "Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}",
        "Accept": "application/vnd.github+json",
    })
    with urllib.request.urlopen(req, timeout=30) as resp:
        jobs = json.load(resp)["jobs"]
    return {j["name"]: j["conclusion"] if j["status"] == "completed" else None for j in jobs}


def wait(names: list[str], read=jobs_of_run, sleep=time.sleep) -> bool:
    """True once every named job passed, False as soon as one ended any other way."""
    told = None
    while True:
        try:
            jobs = read()
        except (OSError, ValueError, KeyError) as e:  # a network or API error says nothing about the tests: ask again
            print(f"could not read the jobs ({e}), asking again", flush=True)
            sleep(POLL_SECONDS)
            continue
        bad = {n: jobs[n] for n in names if jobs.get(n) not in (None, "success")}
        if bad:
            for name, conclusion in bad.items():
                print(f"::error::{name}: {conclusion}", flush=True)
            return False
        # a name that is not in the run (yet) is waited for as well: it never counts as passed
        waiting = [n for n in names if jobs.get(n) is None]
        if not waiting:
            print("every part passed", flush=True)
            return True
        if waiting != told:
            print("waiting for " + ", ".join(waiting), flush=True)
            told = waiting
        sleep(POLL_SECONDS)


if __name__ == "__main__":
    if not sys.argv[1:]:
        sys.exit("name at least one job")
    sys.exit(0 if wait(sys.argv[1:]) else 1)
