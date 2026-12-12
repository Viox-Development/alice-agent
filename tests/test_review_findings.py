"""Tests for the reviewer half of alice/review.py: reading the agents' JSON, merging findings, the verifier, the
workflow audit on changed lines and posting the review to a PR. The agents are fakes; nothing talks to a model."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from alice import review
from alice.review import Finding
from alice.tools.base import ToolError

needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")

INJECTION_WORKFLOW = (
    "on: pull_request_target\n"
    "jobs:\n"
    "  a:\n"
    "    runs-on: ubuntu-latest\n"
    "    steps:\n"
    "      - uses: actions/checkout@v4\n"
    "      - run: echo ${{ github.event.pull_request.title }}\n"
)


def git(repo: Path, *args: str) -> str:
    r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return r.stdout


def make_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.name", "Tester")
    git(repo, "config", "user.email", "tester@example.com")
    (repo / "a.txt").write_text("one\n", encoding="utf-8")
    git(repo, "add", "a.txt")
    git(repo, "commit", "-qm", "base")
    git(repo, "checkout", "-qb", "feature")
    return repo


def finding(file="a.py", line=1, severity="medium", title="t", **kw) -> Finding:
    return Finding(file=file, line=line, severity=severity, title=title, detail=kw.pop("detail", "d"), **kw)


# ------------------------------------------------------------------------------------------------ text helpers
def test_finding_text_includes_verdict_scenario_and_fix():
    f = finding(severity="high", line=7, title="Off by one", scenario="empty list", fix="use <=", verdict="CONFIRMED")
    assert f.text() == ("[high] a.py:7 Off by one (CONFIRMED)\n  d\n  Ne zaman bozulur: empty list\n  Fix: use <=")
    assert finding().text() == "[medium] a.py:1 t\n  d"


def test_shorten_keeps_small_diffs_and_lists_files_of_long_ones():
    assert review.shorten("abc", limit=10) == "abc"
    diff = "+++ b/x.py\n" + "+" * 50 + "\n+++ b/y.py\n+z\n"
    out = review.shorten(diff, limit=20)
    assert out.startswith(diff[:20])
    assert "changed files: x.py, y.py" in out


def test_report_lists_findings_or_says_none():
    assert review.report([]) == "Review finished: no verified problems found."
    assert review.report([finding(), finding(title="u")]).startswith("2 findings (by severity):\n\n[medium] a.py:1 t")


# -------------------------------------------------------------------------------------------------- parse_json
def test_parse_json_reads_plain_and_fenced_json():
    plain = '{"findings": [{"file": "x.py", "line": 1, "title": "t"}, "junk"]}'
    assert review.parse_json(plain, "findings") == [{"file": "x.py", "line": 1, "title": "t"}]
    assert review.parse_json(f"```json\n{plain}\n```", "findings")[0]["file"] == "x.py"


def test_parse_json_finds_the_object_when_prose_has_other_braces():
    # A greedy match from the first "{" to the last "}" failed here and the review reported no problems.
    found = '{"findings": [{"file": "x.py", "line": 1, "title": "t"}]}'
    assert review.parse_json(f"I read {{path}} first.\n{found}", "findings")[0]["title"] == "t"
    assert review.parse_json(f"```json\n{found}\n```\nSee {{x}} too.", "findings")[0]["title"] == "t"


def test_parse_json_skips_objects_without_the_key():
    assert review.parse_json('{"other": []} then {"findings": [{"a": 1}]}', "findings") == [{"a": 1}]
    assert review.parse_json('{"findings": "not a list"}', "findings") == []
    assert review.parse_json("no json at all", "findings") == []
    assert review.parse_json(None, "findings") == []  # type: ignore[arg-type]


def test_finding_from_dict_normalises_and_rejects():
    f = review._finding({"file": " x.py ", "line": "12", "severity": "HIGH", "title": " T " + "x" * 300})
    assert (f.file, f.line, f.severity, len(f.title)) == ("x.py", 12, "high", 200)
    assert review._finding({"file": "x.py", "line": "twelve", "severity": "weird", "title": "t"}).line == 0
    assert review._finding({"file": "x.py", "line": None, "severity": "weird", "title": "t"}).severity == "medium"
    assert review._finding({"file": "x.py", "title": ""}) is None
    assert review._finding({"title": "t"}) is None


def test_dedupe_keeps_the_more_severe_of_near_duplicates():
    low = finding(line=10, severity="low", title="Race in save()")
    high = finding(line=11, severity="high", title="race in SAVE")
    far = finding(line=20, severity="low", title="Race in save()")
    other = finding(file="b.py", line=10, severity="low", title="Race in save()")
    kept = review._dedupe([low, high, far, other])
    assert high in kept and low not in kept and far in kept and other in kept


# ------------------------------------------------------------------------------------------ review with fakes
class FakeAgent:
    def __init__(self, replies, system=""):
        self.replies, self.system, self.prompts = replies, system, []

    def run_turn(self, prompt, max_steps=0):
        self.prompts.append(prompt)
        reply = self.replies(self.system) if callable(self.replies) else self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


def fake_agents(monkeypatch, reviewer, verifier=None):
    made = []

    def agent(cfg, router, cwd, system):
        replies = verifier if system == review.VERIFIER else reviewer
        made.append(FakeAgent(replies, system))
        return made[-1]

    monkeypatch.setattr(review, "_agent", agent)
    return made


def findings_json(*items) -> str:
    return json.dumps({"findings": list(items)})


def test_review_without_findings_skips_the_verifier(monkeypatch, tmp_path):
    made = fake_agents(monkeypatch, [findings_json()])
    assert review.review(None, None, tmp_path, "t", "diff") == []
    assert len(made) == 1


def test_review_without_verify_returns_the_findings_sorted(monkeypatch, tmp_path):
    made = fake_agents(monkeypatch, [findings_json({"file": "b.py", "line": 1, "title": "low one", "severity": "low"},
                                                   {"file": "a.py", "line": 2, "title": "bad", "severity": "critical"})])
    out = review.review(None, None, tmp_path, "t", "diff", verify=False)
    assert [f.severity for f in out] == ["critical", "low"]
    assert len(made) == 1


def test_review_drops_rejected_findings_and_keeps_unchecked_ones(monkeypatch, tmp_path):
    items = [{"file": "a.py", "line": i, "title": f"f{i}", "severity": "high"} for i in range(3)]
    verdicts = json.dumps({"verdicts": [{"id": 0, "verdict": "rejected", "reason": "handled"},
                                        {"id": "1", "verdict": "confirmed", "reason": "yes"},
                                        {"id": "x", "verdict": "REJECTED"}]})
    made = fake_agents(monkeypatch, [findings_json(*items)], [verdicts])
    out = review.review(None, None, tmp_path, "t", "diff")
    assert [(f.title, f.verdict) for f in out] == [("f1", "CONFIRMED"), ("f2", "")]
    assert "id=0" in made[1].prompts[0] and "id=2" in made[1].prompts[0]


def test_review_unknown_focus_falls_back_to_bugs(monkeypatch, tmp_path):
    made = fake_agents(monkeypatch, [findings_json()])
    review.review(None, None, tmp_path, "t", "diff", focus="nonsense")
    assert review.FOCUS["bugs"] in made[0].system


def test_deep_review_merges_focuses_and_survives_a_failing_reviewer(monkeypatch, tmp_path, caplog):
    def reply(system):
        if review.FOCUS["performance"] in system:
            return RuntimeError("no model")
        severity = "high" if review.FOCUS["security"] in system else "low"
        return findings_json({"file": "a.py", "line": 5, "title": "Same bug", "severity": severity})

    fake_agents(monkeypatch, reply)
    out = review.review(None, None, tmp_path, "t", "diff", focus="deep", verify=False)
    assert [(f.title, f.severity) for f in out] == [("Same bug", "high")]
    assert "inceleyici (performance) hata verdi" in caplog.text


def test_agent_gets_only_read_tools_and_the_review_models(monkeypatch, tmp_path):
    import alice.agent
    import alice.tools
    from alice.providers import picker

    class Tool:
        def __init__(self, name):
            self.name = name

        def spec(self):
            return {"name": self.name}

    class Agent:
        def __init__(self, cfg, router, tools, ctx, perms, ui, system_prompt="", is_child=False):
            self.tools, self.system_prompt, self.is_child, self.role = tools, system_prompt, is_child, "brain"

    monkeypatch.setattr(alice.tools, "all_tools", lambda cfg: [Tool("read_file"), Tool("shell"), Tool("grep")])
    monkeypatch.setattr(alice.agent, "Agent", Agent)
    router = SimpleNamespace(role_overrides={})
    monkeypatch.setattr(picker, "chain_for", lambda r, domain: ["strong-model"] if domain == "review" else [])
    a = review._agent(None, router, tmp_path, "SYSTEM")
    assert [t["name"] for t in a.tool_specs()] == ["read_file", "grep"]
    assert a.is_child and a.system_prompt == "SYSTEM"
    assert a.role == "review:code" and router.role_overrides["review:code"] == ["strong-model"]

    def broken(r, domain):
        raise RuntimeError("picker down")

    monkeypatch.setattr(picker, "chain_for", broken)
    assert review._agent(None, SimpleNamespace(role_overrides={}), tmp_path, "S").role == "brain"


# ------------------------------------------------------------------------------------------- workflow audit
def test_workflow_findings_only_on_added_lines_and_skip_rules_verification(monkeypatch, tmp_path):
    path = ".github/workflows/ci.yml"
    (tmp_path / ".github/workflows").mkdir(parents=True)
    (tmp_path / path).write_text(INJECTION_WORKFLOW, encoding="utf-8")
    rows = INJECTION_WORKFLOW.splitlines()
    added = f"--- a/{path}\n+++ b/{path}\n@@ -1,6 +1,7 @@\n" + "".join(f" {r}\n" for r in rows[:6]) + f"+{rows[6]}\n"
    context_only = f"--- a/{path}\n+++ b/{path}\n@@ -1,7 +1,7 @@\n" + "".join(f" {r}\n" for r in rows)
    out = review.workflow_findings(tmp_path, added)
    assert [(f.line, f.verdict) for f in out] == [(7, "KURAL")]
    assert review.workflow_findings(tmp_path, context_only) == []
    assert review.workflow_findings(tmp_path / "elsewhere", added) == []  # not present locally
    assert review.workflow_findings(tmp_path, "+++ b/src/app.py\n@@ -0,0 +1 @@\n+x\n") == []

    # They skip the verifier: a model must not reject a rule finding.
    made = fake_agents(monkeypatch, [findings_json({"file": "a.py", "line": 1, "title": "t"})],
                       [json.dumps({"verdicts": [{"id": 0, "verdict": "REJECTED"}]})])
    assert [f.verdict for f in review.review(None, None, tmp_path, "t", added)] == ["KURAL"]
    assert len(made) == 2


@needs_git
def test_new_untracked_workflow_is_audited_on_the_right_lines(tmp_path):
    repo = make_repo(tmp_path)
    (repo / ".github/workflows").mkdir(parents=True)
    (repo / ".github/workflows/ci.yml").write_text(INJECTION_WORKFLOW, encoding="utf-8")
    _, diff = review.local_diff(repo, base="main")
    assert review._added_lines(diff)[".github/workflows/ci.yml"][1] == "on: pull_request_target"
    out = review.workflow_findings(repo, diff)
    assert [f.line for f in out] == [7] and "injection" in out[0].title.lower()


@needs_git
def test_untracked_files_with_non_ascii_names_are_reviewed(tmp_path):
    repo = make_repo(tmp_path)
    (repo / "türkçe notlar.md").write_text("merhaba\n", encoding="utf-8")
    (repo / "empty.txt").write_text("", encoding="utf-8")
    _, diff = review.local_diff(repo, base="main")
    assert "+++ b/türkçe notlar.md\n@@ -0,0 +1,1 @@\n+merhaba" in diff
    assert "+++ b/empty.txt\n" in diff
    assert review.diff_lines(diff)["türkçe notlar.md"] == {1}


@needs_git
def test_local_diff_without_changes_is_an_error(tmp_path):
    repo = make_repo(tmp_path)
    with pytest.raises(ToolError, match="no changes to review"):
        review.local_diff(repo, base="main")


# ------------------------------------------------------------------------------------------------ anchoring
def test_anchor_uses_the_line_or_the_nearest_diff_line():
    lines = {"a.py": {10, 11, 20}}
    assert review._anchor(finding(line=11), lines) == 11
    assert review._anchor(finding(line=13), lines) == 11
    assert review._anchor(finding(line=18), lines) == 20
    assert review._anchor(finding(line=15), lines) == 0
    assert review._anchor(finding(line=0), {"a.py": {1, 2}}) == 0
    assert review._anchor(finding(file="b.py", line=10), lines) == 0


# ------------------------------------------------------------------------------------------------------ post
class FakeApi:
    def __init__(self, fail_first=False):
        self.fail_first, self.calls = fail_first, []

    def post(self, url, payload):
        self.calls.append((url, payload))
        if self.fail_first and len(self.calls) == 1:
            raise ToolError("HTTP 422: line must be part of the diff")
        return {"id": 99, "html_url": "https://github.com/o/r/pull/1#review-99"}


DIFF = "--- a/a.py\n+++ b/a.py\n@@ -1,2 +1,3 @@\n x\n y\n+z\n"


@pytest.fixture
def remembered(monkeypatch):
    from alice import undercover

    ids = []
    monkeypatch.setattr(undercover, "remember_own", lambda *i: ids.extend(i))
    return ids


def test_post_puts_diff_findings_inline_and_the_rest_in_the_text(remembered):
    from alice.tools.github import ALICE_MARK

    api = FakeApi()
    fs = [finding(line=3, title="inline one"), finding(line=90, title="far away")]
    url = review.post(api, "o/r", 1, "sha1", fs, DIFF)
    assert url.endswith("#review-99") and remembered == [99]
    endpoint, payload = api.calls[0]
    assert endpoint == "/repos/o/r/pulls/1/reviews"
    assert payload["commit_id"] == "sha1" and payload["event"] == "COMMENT"
    assert [(c["path"], c["line"], c["side"]) for c in payload["comments"]] == [("a.py", 3, "RIGHT")]
    assert payload["comments"][0]["body"].endswith(ALICE_MARK)
    assert payload["body"].startswith("Independent review: 2 findings (1 line comments).\n\nFindings outside the diff:")
    assert "far away" in payload["body"] and payload["body"].endswith(ALICE_MARK)


def test_post_fallback_writes_each_finding_once(remembered):
    api = FakeApi(fail_first=True)
    fs = [finding(line=3, title="inline one"), finding(line=90, title="far away")]
    review.post(api, "o/r", 1, "sha1", fs, DIFF)
    body = api.calls[1][1]["body"]
    assert "comments" not in api.calls[1][1]
    assert body.count("far away") == 1 and body.count("inline one") == 1
    assert body.startswith("Independent review: 2 findings.\n\n[medium] a.py:3 inline one")


def test_post_without_findings_or_diff(remembered):
    api = FakeApi()
    review.post(api, "o/r", 1, "sha1", [])
    assert api.calls[0][1]["body"].startswith("Independent review: no verified problems found.\n\n")
    api = FakeApi()
    review.post(api, "o/r", 1, "sha1", [finding(line=4), finding(line=0, title="general")])
    payload = api.calls[0][1]
    assert [c["line"] for c in payload["comments"]] == [4]  # without a diff, the finding's own line is used
    assert payload["body"].startswith("Independent review: 2 findings (1 line comments).")
    api = FakeApi()
    review.post(api, "o/r", 1, "sha1", [finding(line=0)], DIFF)
    assert api.calls[0][1]["body"].startswith("Independent review: 1 findings.\n\nFindings outside the diff:")


@needs_git
def test_local_diff_picks_the_base_and_skips_unreadable_files(tmp_path):
    repo = make_repo(tmp_path)
    (repo / "a.txt").write_text("one\ntwo\n", encoding="utf-8")
    (repo / "blob.bin").write_bytes(b"\xff\xfe\x00bad")
    title, diff = review.local_diff(repo)  # no origin: falls back to origin/main, then to HEAD
    assert title == "branch feature, diff against origin/main"
    assert "+two" in diff and "blob.bin" not in diff
    git(repo, "update-ref", "refs/remotes/origin/main", "main")
    git(repo, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
    assert review.local_diff(repo)[0] == "branch feature, diff against origin/main"
    git(repo, "update-ref", "refs/remotes/origin/trunk", "main")
    git(repo, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/trunk")
    assert review.local_diff(repo)[0] == "branch feature, diff against origin/trunk"


def test_diff_rows_handles_no_newline_markers_and_wrong_counts():
    diff = ("+++ b/a.py\n@@ -1,1 +1,2 @@\n-old\n\\ No newline at end of file\n+new\n+more\n"
            "+++ b/b.py\n@@ -1,1 +1,5 @@\n+only one\ndiff --git a/c.py b/c.py\n+++ b/c.py\n@@ -0,0 +1 @@\n+c\n")
    assert review._added_lines(diff) == {"a.py": {1: "new", 2: "more"}, "b.py": {1: "only one"}, "c.py": {1: "c"}}
