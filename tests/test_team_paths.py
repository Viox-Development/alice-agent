"""Edge paths in alice/team.py: helper fallbacks, timeline and message branches, worktree errors, and the lead's
upkeep loops. No test here runs a model or touches the real machine."""
from __future__ import annotations

import subprocess
import types
from pathlib import Path

import pytest

from alice import team as team_mod
from tests.test_team_more import make_team


# ------------------------------------------------------------------ helpers
def test_research_refs_gives_up_when_the_folder_cannot_be_listed(tmp_path, monkeypatch):
    def broken_glob(self, pattern):
        raise OSError("permission denied")

    monkeypatch.setattr(Path, "glob", broken_glob)
    assert team_mod.research_refs(tmp_path) == {}


def test_research_refs_skips_a_screenshot_it_cannot_read(tmp_path, monkeypatch):
    d = tmp_path / team_mod.RESEARCH_DIR
    d.mkdir()
    (d / "bad-masaustu.png").write_bytes(b"x")
    (d / "good-masaustu.png").write_bytes(b"png")
    real = Path.read_bytes

    def read_bytes(self):
        if self.name.startswith("bad"):
            raise OSError("locked")
        return real(self)

    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    assert team_mod.research_refs(tmp_path) == {"referans-good": "cG5n"}


@pytest.mark.parametrize("value", ["lots", None])
def test_team_compact_cap_falls_back_on_a_bad_setting(value):
    cfg = types.SimpleNamespace(agent={"team_compact_at": value})
    assert team_mod.team_compact_cap(cfg) == 128000


def test_add_usage_adds_the_cost_when_the_provider_reports_one():
    row: dict = {}
    team_mod._add_usage(row, {"prompt_tokens": 10, "completion_tokens": 2, "cost": 0.25})
    team_mod._add_usage(row, {"prompt_tokens": 1, "cost": "n/a"})
    assert row == {"in": 11, "out": 2, "cost": 0.25}


def test_human_failure_explains_each_kind_of_error():
    reasons = [
        "a:m1: cooling down (7200 s)",
        "a:m2: cooling down (30 s)",
        "a:m3: context too_large",
        "a:m4: 429 rate limited",
        "a:m5: 401 unauthorized",
        "a:m6: connect timed out",
        "a:m7: something odd",
    ]
    text = team_mod.human_failure(reasons)
    assert text.startswith("m1 is waiting (opens in ~2 h); m2 is waiting (opens in ~1 min); "
                           "the conversation is too long for m3; m4's quota is used up")
    assert text.endswith("(+3)")


def test_human_failure_lists_each_explanation_once_and_names_the_rest():
    assert team_mod.human_failure(["a:m: 401", "a:m: 403"]) == "m has no API key, or it is invalid"
    assert team_mod.human_failure(["a:m5: 401 unauthorized"]) == "m5 has no API key, or it is invalid"
    assert team_mod.human_failure(["a:m6: network unreachable"]) == "m6 connection problem"
    assert team_mod.human_failure(["a:m7: something odd"]) == "m7: something odd"
    assert team_mod.human_failure([]) == "no model could answer"


def test_rel_keeps_a_path_outside_the_base_as_it_is(tmp_path):
    outside = Path("/elsewhere/file.txt")
    assert team_mod._rel(outside, tmp_path) == str(outside)


def test_write_targets_reads_the_paths_out_of_a_patch():
    patch = "*** Begin Patch\n*** Add File: a.py\n+x\n*** Update File: b.py\n*** End Patch\n"
    assert team_mod.write_targets("apply_patch", {"patch": patch}) == ["a.py", "b.py"]
    assert team_mod.write_targets("write_file", {"path": "c.py", "paths": ["d.py"]}) == ["c.py", "d.py"]


def test_read_original_marks_a_big_file_and_an_unreadable_one(tmp_path, monkeypatch):
    f = tmp_path / "f.txt"
    f.write_text("hello", encoding="utf-8")
    assert team_mod._read_original(f) == "hello"
    monkeypatch.setattr(team_mod, "ORIGINAL_LIMIT", 2)
    assert team_mod._read_original(f) == "\0büyük"
    monkeypatch.setattr(team_mod, "ORIGINAL_LIMIT", 400_000)

    def broken(self, *a, **k):
        raise OSError("locked")

    monkeypatch.setattr(Path, "read_text", broken)
    assert team_mod._read_original(f) == "\0okunamadı"


def test_startupinfo_hides_the_git_window_on_windows(monkeypatch):
    class Info:
        dwFlags = 0
        wShowWindow = 5

    monkeypatch.setattr(team_mod, "sys", types.SimpleNamespace(platform="win32"))
    monkeypatch.setattr(subprocess, "STARTUPINFO", Info, raising=False)
    monkeypatch.setattr(subprocess, "STARTF_USESHOWWINDOW", 1, raising=False)
    si = team_mod._startupinfo()
    assert si.dwFlags & 1 and si.wShowWindow == 0


# ------------------------------------------------------------------ project fixtures
def _member(team, name, status="done", **kw):
    m = team_mod.Member(name=name, task=f"{name} task", cwd=team.cwd, status=status, **kw)
    team.members[name] = m
    team.inbox[name] = []
    return m


@pytest.fixture
def team(workdir, monkeypatch):
    """A project whose agents never start and whose notifications never leave the test."""
    t = make_team(workdir)
    launched: list = []
    t.launched = launched
    monkeypatch.setattr(t, "_launch", lambda m, resume=False: launched.append((m.name, resume)))
    monkeypatch.setattr(t, "_notify", lambda text, kind: None)
    return t


def _lead_texts(team):
    return [x.text for x in team.inbox[team_mod.LEAD]]


class _Git:
    """Fake git: answers by the first word after the folder; every call is recorded."""

    def __init__(self, answers):
        self.answers = answers
        self.calls: list[tuple] = []

    def __call__(self, cwd, *args, timeout=60):
        self.calls.append(args)
        key = next((k for k in self.answers if args[:len(k)] == k), None)
        rc, out, err = self.answers.get(key, (0, "", ""))
        if isinstance(rc, Exception):
            raise rc
        return subprocess.CompletedProcess(["git", *args], rc, out, err)


# ------------------------------------------------------------------ timeline and messages
def test_mark_drops_the_oldest_hundred_when_the_timeline_passes_600(team):
    team.timeline = [{"text": str(i)} for i in range(600)]
    team.mark("alice", "note", "x")
    assert len(team.timeline) == 501 and team.timeline[0]["text"] == "100"


def test_send_refuses_an_empty_message(team):
    with pytest.raises(team_mod.ToolError, match="message is empty"):
        team.send("alice", "backend", "  ")


def test_send_to_all_reaches_every_other_agent_and_the_lead(team, monkeypatch):
    monkeypatch.setattr(team, "_ensure_lead", lambda: None)
    _member(team, "a", status="running")
    _member(team, "b", status="running")
    assert team.send("a", "all", "heads up") == "sent: b, alice"
    assert [x.text for x in team.inbox["b"]] == ["heads up"] and _lead_texts(team) == ["heads up"]
    assert team.inbox["a"] == [] and team.launched == []


def test_a_stopped_project_queues_the_message_without_waking_the_agent(team, monkeypatch):
    monkeypatch.setattr(team, "_ensure_lead", lambda: None)
    m = _member(team, "a", status="done", question="which db?")
    team.stopped = True
    team.send("alice", "a", "use sqlite")
    assert team.inbox["a"][0].text == "use sqlite" and m.question == ""
    assert team.launched == []


def test_wait_until_gives_up_when_cancelled(team):
    assert team.wait_until(lambda: False, 5, cancelled=lambda: True) is False


def test_answer_refuses_an_unknown_question_and_an_empty_answer(team):
    with pytest.raises(team_mod.ToolError, match="question not found"):
        team.answer("nope", "yes")
    team.questions.append({"id": "q1", "text": "which db?", "answer": ""})
    with pytest.raises(team_mod.ToolError, match="the answer is empty"):
        team.answer("q1", " ")


# ------------------------------------------------------------------ adding agents
def test_add_refuses_a_ninth_agent(team):
    for i in range(team_mod.MAX_MEMBERS):
        _member(team, f"m{i}")
    with pytest.raises(team_mod.ToolError, match="at most 8 agents"):
        team.add({"name": "extra", "task": "x"})


@pytest.mark.parametrize(("spec", "error"), [
    ({"isolation": "sandbox"}, "isolation must be"),
    ({"thinking": "max"}, "thinking must be"),
])
def test_add_refuses_an_unknown_isolation_or_thinking_level(team, spec, error):
    with pytest.raises(team_mod.ToolError, match=error):
        team.add({"name": "api", "task": "x", **spec})


def test_add_member_tells_the_others_which_folders_the_newcomer_writes(team):
    _member(team, "a")
    team.add_member({"name": "docs", "task": "write docs", "scope": ["docs"]})
    note = team.inbox["a"][0].text
    assert note.endswith("(writes to: docs)") and ("docs", False) in team.launched


# ------------------------------------------------------------------ worktrees
def test_repo_top_needs_a_git_repository(team, monkeypatch):
    monkeypatch.setattr(team_mod, "_git", _Git({("rev-parse",): (128, "", "not a repo")}))
    with pytest.raises(team_mod.ToolError, match="needs the working folder to be a git repository"):
        team._repo_top()


def test_workdir_explains_why_git_could_not_run(team, monkeypatch):
    def broken():
        raise OSError("git not found")

    monkeypatch.setattr(team, "_repo_top", broken)
    m = team_mod.Member(name="api", task="x", isolation="worktree")
    with pytest.raises(team_mod.ToolError, match=r"api: worktree needs .* \(git not found\)"):
        team._workdir(m)


def test_workdir_reports_a_worktree_that_could_not_be_opened(team, monkeypatch):
    monkeypatch.setattr(team, "_repo_top", lambda: team.cwd)
    monkeypatch.setattr(team_mod, "_git", _Git({("worktree",): (1, "", "fatal: branch exists")}))
    m = team_mod.Member(name="api", task="x", isolation="worktree")
    with pytest.raises(team_mod.ToolError, match="api: could not open the worktree: fatal: branch exists"):
        team._workdir(m)


def test_workdir_still_opens_when_the_exclude_file_cannot_be_read(team, monkeypatch):
    (team.cwd / "excl").mkdir()  # a folder where git's exclude file should be: reading it fails
    monkeypatch.setattr(team, "_repo_top", lambda: team.cwd)
    monkeypatch.setattr(team_mod, "_git", _Git({("rev-parse", "HEAD"): (0, "abc123\n", ""),
                                                ("rev-parse", "--git-path"): (0, "excl\n", "")}))
    m = team_mod.Member(name="api", task="x", isolation="worktree")
    path = team._workdir(m)
    assert path == team.cwd / ".alice-team" / f"{team.id}-api"
    assert m.base_sha == "abc123" and m.branch.startswith("alice-team/api-")


# ------------------------------------------------------------------ launching
def test_launch_does_nothing_for_a_stopped_project_or_a_running_agent(workdir):
    t = make_team(workdir)
    m = _member(t, "a", status="queued")
    t.stopped = True
    t._launch(m)
    assert m.status == "queued" and m.thread is None
    t.stopped = False
    m.status = "running"
    t._launch(m)
    assert m.thread is None


def test_launch_keeps_a_resume_for_later_when_every_slot_is_busy(workdir):
    t = make_team(workdir)
    t.max_parallel = 1
    _member(t, "busy", status="running")
    m = _member(t, "a", status="done")
    t._launch(m, resume=True)
    assert m.resume_wanted and m.status == "done" and m.thread is None


def test_next_resumes_an_agent_that_was_waiting_for_a_slot(team):
    _member(team, "a", status="done", resume_wanted=True)
    team._next()
    assert team.launched == [("a", True)]


def test_an_agent_that_cannot_be_built_fails_with_a_readable_error(team, monkeypatch):
    m = _member(team, "a", status="running")
    team._run_member(m, False)
    assert m.status == "failed"
    assert m.result == "error: RuntimeError: the project can't run in this context"
    assert any("a failed: error: RuntimeError" in t for t in _lead_texts(team))
    assert team.lead_thread is None  # no chat agent here: the lead is not started


@pytest.mark.parametrize(("lang", "text"), [("en", "error: RuntimeError: the project can't run in this context"),
                                            ("tr", "hata: RuntimeError: ")])
def test_the_failure_text_follows_the_interface_language(team, monkeypatch, lang, text):
    """It was Turkish in every language: the text was written without _()."""
    monkeypatch.setenv("ALICE_LANG", lang)
    m = _member(team, "a", status="running")
    team._run_member(m, False)
    assert m.result.startswith(text)


# ------------------------------------------------------------------ design check and councils
def test_slop_report_is_empty_when_the_pattern_check_crashes(team, monkeypatch):
    from alice import design_check

    def broken(root):
        raise ValueError("bad html")

    monkeypatch.setattr(team, "is_design", lambda: True)
    monkeypatch.setattr(design_check, "lint", broken)
    assert team.slop_report() == ""


class _FakeCouncil:
    made: list = []

    def __init__(self, ctx, kind, subject, context, **kw):
        self.kind, self.context, self.stopped = kind, context, False
        self.on_change = self.on_usage = None
        _FakeCouncil.made.append(self)

    def stop(self):
        self.stopped = True

    def snapshot(self):
        return {"kind": self.kind, "state": "running"}

    def run(self):
        return {"kind": self.kind, "state": "stopped" if self.stopped else "done", "findings": [],
                "result": {"decision": "approve", "score": 1.0}}


def test_council_gets_the_pattern_list_and_is_stopped_with_a_stopped_project(team, monkeypatch):
    from alice import council

    _FakeCouncil.made = []
    monkeypatch.setattr(council, "Council", _FakeCouncil)
    monkeypatch.setattr(team, "slop_report", lambda cwd=None: "- gradient text (3)")
    team.stopped = True
    store: list = []
    snap = team._council("work", "api work", "diff", store)
    c = _FakeCouncil.made[0]
    assert f"# {team_mod.SLOP_HEAD}: patterns on the site that look AI-made" in c.context and "gradient text" in c.context
    assert c.stopped and snap["state"] == "stopped" and store == [snap]
    assert team._live_councils == set()


def test_screens_need_a_site_entry(team, monkeypatch):
    from alice import site

    monkeypatch.setattr(site, "find_entry", lambda root: "")
    assert team._screens("final", "", None) == {}


def test_final_screens_show_the_reference_sites_beside_ours(team, monkeypatch):
    from alice import site

    monkeypatch.setattr(site, "find_entry", lambda root: "index.html")
    monkeypatch.setattr(site, "screenshots", lambda root, entry: {"masaustu": "AAA"})
    monkeypatch.setattr(team_mod, "research_refs", lambda root: {"referans-acme": "BBB"})
    assert team._screens("final", "", None) == {"masaustu": "AAA", "referans-acme": "BBB"}


def test_screens_warn_once_when_no_screenshot_can_be_taken(team, monkeypatch):
    from alice import site

    emitted: list = []
    team.parent_ctx.emit = emitted.append
    monkeypatch.setattr(site, "find_entry", lambda root: "index.html")
    monkeypatch.setattr(site, "screenshots", lambda root, entry: {})
    assert team._screens("work", "edit style.css", None) == {}
    assert team._screens("work", "edit style.css", None) == {}
    assert team._screens_warned and len(emitted) == 1
    assert emitted[0].startswith("project: ") and "couldn't see the site" in emitted[0]
    assert team.timeline[-1]["kind"] == "council"


def test_a_stopped_work_council_leaves_the_agent_in_review(team, monkeypatch):
    m = _member(team, "a", status="review")
    monkeypatch.setattr(team, "_council", lambda *a, **k: {"state": "stopped"})
    team._member_council(m)
    assert not m.council_running and m.status == "review" and team.log == []


def test_a_stopped_final_council_waits_for_resume(team, monkeypatch):
    monkeypatch.setattr(team, "_council", lambda *a, **k: {"state": "stopped"})
    team.final_runs = 1
    team._final_council()
    assert team.final_runs == 0 and team._final_pending and _lead_texts(team) == []


def test_the_second_final_rejection_leaves_the_open_problems_to_the_summary(team, monkeypatch):
    monkeypatch.setattr(team, "_council", lambda *a, **k: {"kind": "final", "state": "done",
                                                           "result": {"decision": "revise", "score": 0.3}})
    monkeypatch.setattr(team, "_ensure_lead", lambda: None)
    team.final_runs = 2
    team._final_council()
    assert "didn't approve a second time either" in _lead_texts(team)[-1]


# ------------------------------------------------------------------ user vote
@pytest.mark.parametrize("lang,text", [("en", "there is no council result to vote on"),
                                       ("tr", "oylanacak kurul sonucu yok")])
def test_user_vote_needs_a_finished_council_in_the_interface_language(team, monkeypatch, lang, text):
    """It was Turkish in every language: the text was written without _()."""
    monkeypatch.setenv("ALICE_LANG", lang)
    with pytest.raises(team_mod.ToolError) as e:
        team.user_vote("", "approve")
    assert str(e.value) == text


def _patch_council_tally(monkeypatch, decision):
    from alice import council

    monkeypatch.setattr(council, "retally", lambda snap, vote: {**snap, "result": {"decision": decision, "score": 0.5}})
    monkeypatch.setattr(council, "fix_list", lambda snap: "- fix the login")
    monkeypatch.setattr(council, "report", lambda snap: f"Council: {decision}")


def test_a_user_vote_that_turns_into_revise_sends_the_work_back(team, monkeypatch):
    _patch_council_tally(monkeypatch, "revise")
    m = _member(team, "a", status="review", councils=[{"state": "done", "result": {}}])
    assert team.user_vote("a", "reject", "login is broken") == "revise"
    text = team.inbox["a"][-1].text
    assert "The council (with your vote) asked for a fix" in text and "- user: login is broken" in text
    assert m.reviews == 1


def test_a_user_vote_on_the_whole_project_goes_to_the_lead(team, monkeypatch):
    _patch_council_tally(monkeypatch, "approve")
    monkeypatch.setattr(team, "_ensure_lead", lambda: None)
    team.councils = [{"state": "failed", "result": {}}]
    assert team.user_vote("", "approve") == "approve"
    assert _lead_texts(team) == ["The user voted in the council; the new result:\nCouncil: approve"]


# ------------------------------------------------------------------ review, merge, diff, revert
def test_review_refuses_to_approve_a_running_agent_or_revise_without_feedback(team):
    _member(team, "a", status="running")
    with pytest.raises(team_mod.ToolError, match="a is running right now"):
        team.review_member("a", True)
    with pytest.raises(team_mod.ToolError, match="write the feedback for a fix"):
        team.review_member("a", False, " ")


def test_review_passes_on_a_merge_error_that_is_not_a_conflict(team, monkeypatch):
    _member(team, "a", status="review", branch="alice-team/a")

    def merge(m):
        raise team_mod.ToolError("could not commit on a's branch")

    monkeypatch.setattr(team, "_merge", merge)
    with pytest.raises(team_mod.ToolError, match="could not commit"):
        team.review_member("a", True)


def test_merge_stops_when_the_leftover_changes_cannot_be_committed(team, monkeypatch):
    monkeypatch.setattr(team, "_repo_top", lambda: team.cwd)
    monkeypatch.setattr(team_mod, "_git", _Git({("status",): (0, " M a.py\n", ""),
                                                ("-c", "user.name=ALICE", "-c", "user.email=alice@localhost", "commit"):
                                                    (1, "", "hook failed")}))
    m = _member(team, "a", branch="alice-team/a")
    with pytest.raises(team_mod.ToolError, match="could not commit on a's branch: hook failed"):
        team._merge(m)


def test_merge_has_nothing_to_do_when_the_branch_is_already_in(team, monkeypatch):
    git = _Git({("merge-base",): (0, "", "")})
    monkeypatch.setattr(team, "_repo_top", lambda: team.cwd)
    monkeypatch.setattr(team_mod, "_git", git)
    m = _member(team, "a", branch="alice-team/a")
    assert team._merge(m) == "nothing new to merge on the branch"
    assert not any(c[:1] == ("merge",) or "merge" in c[4:5] for c in git.calls)


def test_diff_notes_a_file_too_big_to_compare_and_a_deleted_one(team):
    big = team.cwd / "big.bin"
    big.write_text("x", encoding="utf-8")
    _member(team, "a", originals={str(big): "\0büyük", str(team.cwd / "gone.py"): "print(1)\n"})
    text = team.diff("a")
    assert "--- big.bin: the file is too large or couldn't be read; no diff shown" in text
    assert "--- a/gone.py\n+++ /dev/null\n@@ file deleted @@" in text


def test_revert_refuses_a_running_agent_and_skips_what_it_cannot_restore(team):
    _member(team, "busy", status="running")
    with pytest.raises(team_mod.ToolError, match="busy is running; stop it first"):
        team.revert("busy")
    blocker = team.cwd / "blocker"
    blocker.write_text("i am a file", encoding="utf-8")
    ok = team.cwd / "ok.py"
    ok.write_text("new", encoding="utf-8")
    _member(team, "a", originals={str(team.cwd / "huge.bin"): "\0büyük",
                                  str(blocker / "inside.py"): "old",  # its folder is a file: cannot be written
                                  str(ok): "old"})
    assert team.revert("a") == ["ok.py"]
    assert ok.read_text(encoding="utf-8") == "old" and team.members["a"].originals == {}


def test_restart_refuses_a_running_agent(team):
    _member(team, "a", status="running")
    with pytest.raises(team_mod.ToolError, match="a is running; stop it first"):
        team.restart("a")


def test_finish_opens_the_pull_request_and_adds_it_to_the_summary(team, monkeypatch):
    from alice import team_pr

    monkeypatch.setattr(team_pr, "open_pr", lambda t: "PR opened: #12")
    team.pr, team.pr_branch = True, "alice/project"
    team.finish("Added the API.")
    assert team.summary == "Added the API.\n\nPR opened: #12"
    assert team.finished and any(e["kind"] == "pr" for e in team.timeline)
