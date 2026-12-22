"""Give the macOS app of a release more chances, and say so out loud when it is still missing (#1754).

GitHub has few Macs. When none is free, it cancels the job after 15 minutes, and v0.8.0 went out without
ALICE-macOS.dmg while nobody noticed. The workflow "macOS app, once more" starts this after the first try for a release:

  * the job never got a machine: wait, start it again, up to three times over the next hours;
  * it failed on a machine, or every try ended without one: open an issue that names the release and says what to press.

Reads GITHUB_EVENT_PATH (the finished run) and uses GITHUB_TOKEN (actions: write, contents: read, issues: write).
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from typing import Any

ASSET = "ALICE-macOS.dmg"
WAITS = (10 * 60, 30 * 60, 60 * 60)  # s before the second, third and fourth try
POLL_SECONDS = 60
TAG = re.compile(r"v\d+\.\d+\.\d+(-(alpha|beta|rc)\.\d+)?")


def api(path: str, body: dict[str, Any] | None = None) -> Any:
    """One GitHub REST call for this repository; a body makes it a POST. None for 404."""
    req = urllib.request.Request(
        f"{os.environ['GITHUB_API_URL']}/repos/{os.environ['GITHUB_REPOSITORY']}/{path}",
        data=None if body is None else json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}", "Accept": "application/vnd.github+json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            text = resp.read()
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise
    return json.loads(text) if text.strip() else {}


def attached(tag: str, call=api) -> bool:
    release = call(f"releases/tags/{tag}") or {}
    return any(a.get("name") == ASSET for a in release.get("assets", []))


def no_machine(run_id: int, call=api) -> bool:
    """Did every job that didn't pass end without ever having a machine?"""
    jobs = (call(f"actions/runs/{run_id}/jobs?filter=latest&per_page=100") or {}).get("jobs", [])
    lost = [j for j in jobs if j.get("conclusion") != "success"]
    return bool(lost) and all(not j.get("runner_id") for j in lost)


def finished(run_id: int, call=api, sleep=time.sleep) -> None:
    """Wait until the run is over, whoever started it again."""
    while True:
        try:
            if (call(f"actions/runs/{run_id}") or {}).get("status") == "completed":
                return
        except (OSError, ValueError) as e:  # says nothing about the build: ask again
            print(f"could not read the run ({e}), asking again", flush=True)
        sleep(POLL_SECONDS)


def report(tag: str, run_id: int, why: str, call=api) -> None:
    """An open issue for this release, unless there is one."""
    title = f"{tag} has no {ASSET}"
    open_ones = call("issues?state=open&labels=macos&per_page=100") or []
    if any(i.get("title") == title for i in open_ones):
        return
    repo = f"{os.environ.get('GITHUB_SERVER_URL', 'https://github.com')}/{os.environ['GITHUB_REPOSITORY']}"
    call("issues", {"title": title, "labels": ["macos", "installer"], "body": (
        f"{why}\n\nRun: {repo}/actions/runs/{run_id}\n\n"
        f"To build it: [Actions → macOS app]({repo}/actions/workflows/macos.yml) → **Run workflow**, with the tag `{tag}`. "
        "It adds the file to the release by itself. Close this issue when the file is there.")})


def again(tag: str, run_id: int, call=api, sleep=time.sleep) -> bool:
    """True when the release has its file in the end."""
    for wait in (*WAITS, None):
        if attached(tag, call):
            print(f"{tag} has {ASSET}", flush=True)
            return True
        if not no_machine(run_id, call):
            why = "The macOS build failed."
            break
        if wait is None:
            why = f"GitHub had no Mac for the build, {len(WAITS) + 1} times in a row."
            break
        print(f"no Mac was free, trying again in {wait // 60} minutes", flush=True)
        sleep(wait)
        if not attached(tag, call):  # somebody may have built it by hand meanwhile
            call(f"actions/runs/{run_id}/rerun-failed-jobs", {})
            sleep(POLL_SECONDS)  # until the run counts as running again
            finished(run_id, call, sleep)
    report(tag, run_id, why, call)
    print(f"::error::{tag} has no {ASSET}. {why}", flush=True)
    return False


def main() -> int:
    with open(os.environ["GITHUB_EVENT_PATH"], encoding="utf-8") as f:
        run = json.load(f)["workflow_run"]
    tag = str(run.get("head_branch") or "")  # for a release event: its tag
    if not TAG.fullmatch(tag):
        print(f"::error::not a release tag: {tag!r}")
        return 1
    return 0 if again(tag, int(run["id"])) else 1


if __name__ == "__main__":
    sys.exit(main())
