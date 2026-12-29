"""The session tool (alice/tools/sessions.py) and the code_review tool (alice/tools/review.py).

Both only steer other parts of ALICE: the session tool talks to the app's SessionsAPI (ctx.state["sessions"]) and
code_review hands the diff to alice/review.py. The tests stand in for those parts with small fakes, so they run with
no app, no git repository, no GitHub and no model.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from alice import review
from alice.tools import github
from alice.tools.base import READ, SEND, WRITE, ToolContext, ToolError
from alice.tools.review import CodeReview
from alice.tools.sessions import Session
from tests.conftest import make_config


class FakeSessions:
    """Stands in for the app's SessionsAPI: records each call and answers with what the test set."""

    def __init__(self, rows: list[dict[str, str]] | None = None, start_err: str = "", message_err: str = ""):
        self.rows = rows or []
        self.start_err, self.message_err = start_err, message_err
        self.started: list[tuple[str, str, bool]] = []
        self.messages: list[tuple[str, str]] = []

    def start(self, prompt: str, title: str, fork: bool) -> tuple[str, str]:
        self.started.append((prompt, title, fork))
        return ("", self.start_err) if self.start_err else (f"s{len(self.started)}", "")

    def linked(self) -> list[dict[str, str]]:
        return self.rows

    def message(self, sid: str, text: str) -> str:
        self.messages.append((sid, text))
        return self.message_err


def _ctx(tmp_path: Path, **state: Any) -> ToolContext:
    return ToolContext(cwd=tmp_path, config=make_config({"brain": ["a:m"]}), state=dict(state))


# --- session -----------------------------------------------------------------------------------------------------


def test_session_outside_the_app_says_so(tmp_path):
    with pytest.raises(ToolError, match="only be started in the ALICE app"):
        Session().run(_ctx(tmp_path), action="list")


def test_session_list_reads_as_read_and_everything_else_as_write():
    tool = Session()
    assert tool.risk_for({"action": "list"}) == READ
    for action in ("start", "handoff", "message"):
        assert tool.risk_for({"action": action}) == WRITE


def test_session_summary_names_the_action_and_its_target():
    tool = Session()
    assert tool.summary({"action": "start", "title": "Build the site"}) == "start Build the site"
    assert tool.summary({"action": "message", "id": "s7"}) == "message s7"
    assert tool.summary({"action": "list"}) == "list"


def test_session_list_with_no_sessions(tmp_path):
    out = Session().run(_ctx(tmp_path, sessions=FakeSessions()), action="list")
    assert out.text == "no sessions were started from this chat"


def test_session_list_gives_one_line_per_session(tmp_path):
    rows = [{"id": "s1", "title": "Site", "state": "running"}, {"id": "s2", "title": "Docs", "state": "finished/idle"}]
    out = Session().run(_ctx(tmp_path, sessions=FakeSessions(rows)), action="list")
    assert out.text.splitlines() == ["s1  Site  [running]", "s2  Docs  [finished/idle]"]


@pytest.mark.parametrize("args", [{"id": "s1"}, {"prompt": "also add tests"}, {}])
def test_session_message_needs_both_id_and_prompt(tmp_path, args):
    api = FakeSessions()
    with pytest.raises(ToolError, match="message needs id and prompt"):
        Session().run(_ctx(tmp_path, sessions=api), action="message", **args)
    assert api.messages == []


def test_session_message_is_passed_on(tmp_path):
    api = FakeSessions()
    out = Session().run(_ctx(tmp_path, sessions=api), action="message", id="s1", prompt="also add tests")
    assert api.messages == [("s1", "also add tests")]
    assert "s1" in out.text


def test_session_message_error_from_the_app_reaches_the_model(tmp_path):
    api = FakeSessions(message_err="no such session was started from this chat")
    with pytest.raises(ToolError, match="no such session"):
        Session().run(_ctx(tmp_path, sessions=api), action="message", id="s9", prompt="hi")


def test_session_unknown_action(tmp_path):
    api = FakeSessions()
    with pytest.raises(ToolError, match="unknown action: pause"):
        Session().run(_ctx(tmp_path, sessions=api), action="pause", prompt="x")
    assert api.started == []


@pytest.mark.parametrize("prompt", ["", "   \n  "])
def test_session_start_needs_a_prompt(tmp_path, prompt):
    api = FakeSessions()
    with pytest.raises(ToolError, match="prompt is required"):
        Session().run(_ctx(tmp_path, sessions=api), action="start", prompt=prompt)
    assert api.started == []


def test_session_start_trims_the_prompt_and_keeps_the_title(tmp_path):
    api = FakeSessions()
    out = Session().run(_ctx(tmp_path, sessions=api), action="start", prompt="  Build the site\n", title="Site")
    assert api.started == [("Build the site", "Site", False)]
    assert out.text.startswith("Separate session started: s1 ('Site').")
    assert "[Session finished]" in out.text
    assert "Leave this job here" not in out.text


def test_session_start_without_a_title_uses_the_first_line_of_the_prompt(tmp_path):
    api = FakeSessions()
    Session().run(_ctx(tmp_path, sessions=api), action="start", prompt="Translate the docs\nAll of docs/, into Turkish")
    assert api.started[0][1] == "Translate the docs"


def test_session_start_title_is_cut_at_80_characters(tmp_path):
    api = FakeSessions()
    Session().run(_ctx(tmp_path, sessions=api), action="start", prompt="p", title="x" * 200)
    assert api.started[0][1] == "x" * 80


def test_session_start_fork_is_passed_on(tmp_path):
    api = FakeSessions()
    Session().run(_ctx(tmp_path, sessions=api), action="start", prompt="Go on with it", fork=True)
    assert api.started[0][2] is True


def test_session_handoff_always_forks_and_sends_the_model_back_to_the_user(tmp_path):
    api = FakeSessions()
    out = Session().run(_ctx(tmp_path, sessions=api), action="handoff", prompt="Finish the refactor", title="Refactor")
    assert api.started == [("Finish the refactor", "Refactor", True)]
    assert "Leave this job here; go back to the user's new request." in out.text
    assert "[Session finished]" not in out.text


def test_session_start_error_from_the_app_reaches_the_model(tmp_path):
    api = FakeSessions(start_err="the limit of 3 background chats is reached; try again when one finishes")
    with pytest.raises(ToolError, match="limit of 3 background chats"):
        Session().run(_ctx(tmp_path, sessions=api), action="start", prompt="Build the site")


# --- code_review ---------------------------------------------------------------------------------------------------


class FakeReview:
    """Stands in for alice/review.py and the GitHub helpers code_review uses, and records the calls."""

    def __init__(self, monkeypatch, findings: list[Any] | None = None):
        self.calls: list[tuple[str, tuple[Any, ...]]] = []
        self.findings = findings if findings is not None else ["F1"]
        self.api = object()

        def local_diff(cwd, base=""):
            self.calls.append(("local_diff", (cwd, base)))
            return "branch topic, diff against origin/main", "LOCAL DIFF"

        def pr_diff(api, repo, number):
            self.calls.append(("pr_diff", (api, repo, number)))
            return f"PR #{number}: Fix it", "PR DIFF", "abc123"

        def run_review(cfg, router, cwd, title, diff, focus="bugs", verify=True, live=None):
            self.calls.append(("review", (title, diff, focus, verify)))
            return self.findings

        def report(findings):
            return f"{len(findings)} findings"

        def post(api, repo, number, sha, findings, diff=""):
            self.calls.append(("post", (api, repo, number, sha, findings, diff)))
            return f"https://github.com/{repo}/pull/{number}#review"

        def fake_api(ctx):
            self.calls.append(("api", ()))
            return self.api

        def fake_repo(_self, ctx, repo):
            self.calls.append(("repo", (repo,)))
            return repo or "owner/origin"

        monkeypatch.setattr(review, "local_diff", local_diff)
        monkeypatch.setattr(review, "pr_diff", pr_diff)
        monkeypatch.setattr(review, "review", run_review)
        monkeypatch.setattr(review, "report", report)
        monkeypatch.setattr(review, "post", post)
        monkeypatch.setattr(github, "_api", fake_api)
        monkeypatch.setattr(github.GitHub, "_repo", fake_repo)

    def names(self) -> list[str]:
        return [name for name, _ in self.calls]

    def args(self, name: str) -> tuple[Any, ...]:
        return next(a for n, a in self.calls if n == name)


def _review_ctx(tmp_path: Path, router: Any = "router") -> tuple[ToolContext, list[str]]:
    said: list[str] = []
    ctx = ToolContext(cwd=tmp_path, config=make_config({"brain": ["a:m"]}), router=router, emit=said.append)
    return ctx, said


def test_code_review_is_read_only_unless_it_posts():
    tool = CodeReview()
    assert tool.risk_for({}) == READ
    assert tool.risk_for({"target": "pr", "number": 3}) == READ
    assert tool.risk_for({"target": "pr", "number": 3, "post": True}) == SEND
    assert tool.parallel_safe is False


def test_code_review_summary_names_what_is_reviewed_and_the_focus():
    tool = CodeReview()
    assert tool.summary({}) == "local changes (bugs)"
    assert tool.summary({"number": 12, "focus": "security"}) == "PR #12 (security)"


def test_code_review_needs_a_model_router(tmp_path, monkeypatch):
    fake = FakeReview(monkeypatch)
    ctx, _ = _review_ctx(tmp_path, router=None)
    with pytest.raises(ToolError, match="no model router"):
        CodeReview().run(ctx)
    assert fake.calls == []


def test_code_review_local_by_default(tmp_path, monkeypatch):
    fake = FakeReview(monkeypatch, findings=["F1", "F2"])
    ctx, said = _review_ctx(tmp_path)
    out = CodeReview().run(ctx, base="origin/dev")
    assert fake.names() == ["local_diff", "review"]
    assert fake.args("local_diff") == (tmp_path, "origin/dev")
    assert fake.args("review") == ("branch topic, diff against origin/main", "LOCAL DIFF", "bugs", True)
    assert out.text == "2 findings"
    assert said == ["independent review started: branch topic, diff against origin/main",
                    "independent review finished"]


def test_code_review_reviews_the_folder_named_in_repo(tmp_path, monkeypatch):
    """The working folder is often not the project's (the memory vault): a path in repo was ignored."""
    project = tmp_path / "project"
    project.mkdir()
    fake = FakeReview(monkeypatch)
    CodeReview().run(_review_ctx(tmp_path)[0], repo=str(project))
    assert fake.args("local_diff")[0] == project
    CodeReview().run(_review_ctx(tmp_path)[0], repo="owner/name")  # not a folder here: the working folder as before
    assert [args for name, args in fake.calls if name == "local_diff"][-1][0] == tmp_path


def test_code_review_outside_a_repository_says_which_folder_to_give(tmp_path, monkeypatch):
    project, vault = tmp_path / "project", tmp_path / "vault"
    (project / ".git").mkdir(parents=True)
    vault.mkdir()

    def local_diff(cwd, base=""):
        raise ToolError(f"{cwd} is not a git repository. To open one from GitHub use github action=clone.")

    monkeypatch.setattr(review, "local_diff", local_diff)
    ctx, _said = _review_ctx(vault)
    ctx.state["work_dirs"] = [str(project)]
    with pytest.raises(ToolError) as e:
        CodeReview().run(ctx)
    assert "Give the project's folder in repo" in str(e.value) and str(project) in str(e.value)


def test_code_review_passes_focus_and_verify_on(tmp_path, monkeypatch):
    fake = FakeReview(monkeypatch)
    ctx, _ = _review_ctx(tmp_path)
    CodeReview().run(ctx, focus="deep", verify=False)
    assert fake.args("review")[2:] == ("deep", False)


def test_code_review_number_alone_means_a_pr(tmp_path, monkeypatch):
    fake = FakeReview(monkeypatch)
    ctx, said = _review_ctx(tmp_path)
    out = CodeReview().run(ctx, number=42)
    assert fake.names() == ["api", "repo", "pr_diff", "review"]
    assert fake.args("repo") == ("",)
    assert fake.args("pr_diff") == (fake.api, "owner/origin", 42)
    assert fake.args("review")[:2] == ("PR #42: Fix it", "PR DIFF")
    assert said[0] == "independent review started: PR #42: Fix it"
    assert "Posted to the PR" not in out.text


def test_code_review_pr_needs_a_number(tmp_path, monkeypatch):
    fake = FakeReview(monkeypatch)
    ctx, _ = _review_ctx(tmp_path)
    with pytest.raises(ToolError, match="target=pr needs number"):
        CodeReview().run(ctx, target="pr")
    assert fake.calls == []


def test_code_review_pr_on_another_repo(tmp_path, monkeypatch):
    fake = FakeReview(monkeypatch)
    ctx, _ = _review_ctx(tmp_path)
    CodeReview().run(ctx, target="pr", number=7, repo="viox/alice")
    assert fake.args("pr_diff") == (fake.api, "viox/alice", 7)


def test_code_review_post_writes_the_findings_to_the_pr(tmp_path, monkeypatch):
    fake = FakeReview(monkeypatch, findings=["F1"])
    ctx, said = _review_ctx(tmp_path)
    out = CodeReview().run(ctx, target="pr", number=7, repo="viox/alice", post=True)
    assert fake.names() == ["api", "repo", "pr_diff", "review", "api", "post"]
    assert fake.args("post") == (fake.api, "viox/alice", 7, "abc123", ["F1"], "PR DIFF")
    assert out.text == "1 findings\n\nPosted to the PR as a review: https://github.com/viox/alice/pull/7#review"
    assert said[-1] == "independent review finished"


def test_code_review_post_is_refused_for_local_changes(tmp_path, monkeypatch):
    fake = FakeReview(monkeypatch)
    ctx, said = _review_ctx(tmp_path)
    with pytest.raises(ToolError, match="post only with target=pr"):
        CodeReview().run(ctx, target="local", post=True)
    assert fake.calls == []
    assert said == []


def test_session_message_answer_is_written_in_english(tmp_path):
    # Tool results are model-facing text and are written in English (AGENTS.md); the message answer was Turkish.
    out = Session().run(_ctx(tmp_path, sessions=FakeSessions()), action="message", id="s1", prompt="also add tests")
    assert out.text == "Sent to session s1."


@pytest.mark.parametrize("title", ["", "   ", "\n\t"])
def test_session_start_blank_title_falls_back_to_the_prompt(tmp_path, title):
    # A title of only spaces counted as a title, so the sidebar showed an empty name for the new session.
    api = FakeSessions()
    out = Session().run(_ctx(tmp_path, sessions=api), action="start", prompt="\n  Translate the docs  \nAll of docs/",
                        title=title)
    assert api.started[0][1] == "Translate the docs"
    assert out.text.startswith("Separate session started: s1 ('Translate the docs').")


def test_session_start_answer_names_the_title_the_sidebar_shows(tmp_path):
    # The answer cut the prompt at 40 characters (leading spaces and newlines included) instead of naming the title
    # the session was given, so the model and the sidebar called the same session by different names.
    api = FakeSessions()
    long_line = "Rewrite the whole settings page so every option has a help text"
    out = Session().run(_ctx(tmp_path, sessions=api), action="start", prompt="  " + long_line, title="  Settings  ")
    assert api.started[0][1] == "Settings"
    assert out.text.startswith("Separate session started: s1 ('Settings').")
    out = Session().run(_ctx(tmp_path, sessions=api), action="start", prompt="  " + long_line)
    assert api.started[1][1] == long_line
    assert out.text.startswith(f"Separate session started: s2 ('{long_line}').")
