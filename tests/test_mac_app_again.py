"""A release without its macOS file gets more tries and is not passed over in silence (.github/scripts/mac_app_again.py)."""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / ".github" / "scripts" / "mac_app_again.py"


@pytest.fixture
def mac(monkeypatch):
    spec = importlib.util.spec_from_file_location("mac_app_again", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")
    return mod


class GitHub:
    """Each try takes the next of `tries`: "none" (no Mac was free), "broken" (failed on one) or "ok"."""

    def __init__(self, *tries: str, issues=()):
        self.tries, self.n, self.issues, self.slept = tries, 0, list(issues), []

    def __call__(self, path, body=None):
        now = self.tries[self.n]
        if path.startswith("releases/tags/"):
            names = ["ALICE-Setup.exe"] + (["ALICE-macOS.dmg"] if now == "ok" else [])
            return {"assets": [{"name": n} for n in names]}
        if path.endswith("/rerun-failed-jobs"):
            assert body is not None
            self.n += 1
            return {}
        if "/jobs?" in path:
            return {"jobs": [{"conclusion": {"none": "cancelled", "broken": "failure", "ok": "success"}[now],
                              "runner_id": 0 if now == "none" else 7}]}
        if path.startswith("issues?"):
            return self.issues
        if path == "issues":
            self.issues.append(body)
            return {}
        return {"status": "completed"}

    def sleep(self, seconds):
        self.slept.append(seconds)


def test_a_release_with_its_file_is_left_alone(mac):
    hub = GitHub("ok")
    assert mac.again("v1.0.0", 5, hub, hub.sleep) and not hub.slept and not hub.issues


def test_no_free_mac_is_tried_again_later(mac):
    hub = GitHub("none", "none", "ok")
    assert mac.again("v1.0.0", 5, hub, hub.sleep)
    assert hub.n == 2 and not hub.issues
    assert [s for s in hub.slept if s != mac.POLL_SECONDS] == list(mac.WAITS[:2])


def test_no_mac_at_all_opens_one_issue_that_says_what_to_press(mac):
    hub = GitHub("none", "none", "none", "none")
    assert not mac.again("v1.0.0", 5, hub, hub.sleep)
    assert hub.n == 3 and [i["title"] for i in hub.issues] == ["v1.0.0 has no ALICE-macOS.dmg"]
    body = hub.issues[0]["body"]
    assert "Run workflow" in body and "`v1.0.0`" in body and "https://github.com/o/r/actions/runs/5" in body
    mac.report("v1.0.0", 6, "again", hub)
    assert len(hub.issues) == 1  # not a second one for the same release


def test_a_broken_build_is_not_tried_again(mac):
    hub = GitHub("broken")
    assert not mac.again("v1.0.0", 5, hub, hub.sleep)
    assert not hub.slept and hub.n == 0 and "failed" in hub.issues[0]["body"]


def test_only_a_release_tag_is_taken(mac, monkeypatch, tmp_path):
    event = tmp_path / "event.json"
    event.write_text('{"workflow_run": {"id": 5, "head_branch": "main"}}', encoding="utf-8")
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event))
    monkeypatch.setattr(mac, "again", lambda *a: pytest.fail("not a release"))
    assert mac.main() == 1


def test_the_workflow_watches_the_mac_build_and_only_releases():
    flow = (ROOT / ".github/workflows/macos-again.yml").read_text(encoding="utf-8")
    build = (ROOT / ".github/workflows/macos.yml").read_text(encoding="utf-8")
    name = re.search(r"^name: (.+)$", build, re.M).group(1)
    assert f'workflows: ["{name}"]' in flow  # renamed there, it would watch nothing
    assert "workflow_run.event == 'release'" in flow
