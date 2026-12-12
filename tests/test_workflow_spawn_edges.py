"""Workflow agents (alice/workflow/spawn.py) at their edges: JSON written as text among other braces, a stop or an error
before the work, a provider that never comes back, empty answers, a lost outside-content file, and worktrees that git
can't open or can't vouch for."""

from __future__ import annotations

import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from alice import subagents
from alice.providers.router import AllProvidersFailed
from alice.tools.base import ToolError
from alice.workflow import spawn as spawn_mod
from alice.workflow.engine import AgentResult
from alice.workflow.spawn import _json_answer, _Worktree, make_spawn
from tests.test_agent import make_agent
from tests.test_workflow_tool import NUMBER, _repo, call, spawn_one


# ------------------------------------------------------------------------------------------------ JSON as text
@pytest.mark.parametrize("text, value", [
    ('Filled in {name} first, then: {"n": 3}', {"n": 3}),  # a placeholder before the object
    ('{"n": 1} and later {"n": 2}', {"n": 1}),  # the first whole object
    ('result: {"n": {"deep": [1, 2]}} done', {"n": {"deep": [1, 2]}}),
    ('```json\n{"n": 4}\n```', {"n": 4}),
    ("[1, 2, 3]", None),  # not an object
    ('{"n": 1', None),  # cut off
    ("", None),
    (None, None),
])
def test_json_answer_finds_the_first_whole_object(text, value):
    assert _json_answer(text) == value


def test_json_answer_gives_up_after_many_braces():
    assert _json_answer("{" * 60 + '{"n": 1}') is None  # tries are bounded
    assert _json_answer("{x} " * 10 + '{"n": 1}') == {"n": 1}


def test_schema_answer_written_as_text_beside_other_braces(workdir):
    # The greedy match took everything from the first "{" to the last "}" and failed: every try was wasted.
    agent, _, _ = make_agent(['I used {path} as the key. {"n": 7}'], workdir)
    res, _ = spawn_one(agent, call(schema=NUMBER))
    assert res.ok and res.value == {"n": 7}


# ------------------------------------------------------------------------------------------------ before the work
def test_a_stop_before_the_start_spends_nothing(workdir):
    agent, provs, _ = make_agent(["never"], workdir)
    stop = threading.Event()
    stop.set()
    res, _ = spawn_one(agent, call(), cancel=stop)
    assert not res.ok and res.error == "stopped" and not provs["a"].calls


def test_an_unexpected_error_fails_only_this_agent(workdir, monkeypatch):
    agent, _, _ = make_agent(["x"], workdir)

    def broken(self, *a, **k):
        raise RuntimeError("no tools today")

    monkeypatch.setattr(spawn_mod.Spawner, "_build", broken)
    res, _ = spawn_one(agent, call())
    assert not res.ok and res.error == "RuntimeError: no tools today"


def test_a_model_without_a_chain_has_no_fallback(workdir, monkeypatch):
    agent, _, _ = make_agent(["x"], workdir)
    sp = make_spawn(agent, agent.ctx)

    def no_chain(self, role):
        raise KeyError(role)

    monkeypatch.setattr(type(agent.router), "chain", no_chain)
    ui = spawn_mod._UI(subagents.Sub("x", "x", "x"), None, lambda ev: None)
    child, _steps = sp._build(call(model="a:other"), ui, subagents.child_context(agent.ctx), None)
    assert child.role == "workflow" and child.router.role_overrides["workflow"] == ["a:other"]


def test_a_broken_status_listener_does_not_stop_the_agent(workdir):
    agent, _, _ = make_agent(["done"], workdir)

    def progress(p):
        raise RuntimeError("panel closed")

    res = make_spawn(agent, agent.ctx)(call(), threading.Event(), progress)
    assert res.ok and res.text == "done"


# ------------------------------------------------------------------------------------------------ the conversation
def test_a_stop_while_waiting_for_the_models(workdir, monkeypatch):
    monkeypatch.setattr(spawn_mod, "PROVIDER_DELAYS", (30.0, 30.0))
    agent, _, _ = make_agent(["never"], workdir)
    stop = threading.Event()

    def down(self, role, *a, **kw):
        threading.Timer(0.2, stop.set).start()  # the stop comes while the agent waits for the next try
        raise AllProvidersFailed(role, ["a:m: 503"])

    monkeypatch.setattr(type(agent.router), "chat", down)
    res, _ = spawn_one(agent, call(), cancel=stop)
    assert not res.ok and res.error == "stopped"


def test_empty_answers_are_asked_for_again_then_fail(workdir):
    asks = []

    def model(m, messages, tools, **kw):
        asks.append(messages[-1]["content"])
        return ""

    agent, _, _ = make_agent(model, workdir)
    res, _ = spawn_one(agent, call())
    assert not res.ok and len(asks) == 3 and asks[-1] == "Your answer was empty. Write the result now."
    assert res.error  # the agent's own note, or that the answer was empty


def test_empty_then_an_answer(workdir):
    agent, _, _ = make_agent(["", "here it is"], workdir)
    res, _ = spawn_one(agent, call())
    assert res.ok and res.text == "here it is"


# ------------------------------------------------------------------------------------------------ afterwards
def test_the_outside_content_mark_survives_a_folder_that_is_gone(workdir, monkeypatch, tmp_path):
    agent, _, _ = make_agent(["read it"], workdir)
    sp = make_spawn(agent, agent.ctx)
    sp.folder = tmp_path / "deleted-run"  # the run's folder was removed by hand
    monkeypatch.setattr(spawn_mod.guard, "tainted", lambda ctx: "web pages")
    assert sp(call(), threading.Event(), lambda p: None).ok
    assert sp.tainted == "web pages" and not sp.folder.exists()


def _kept_tree(where="changes kept in worktree /w, branch alice/x"):
    return SimpleNamespace(finish=lambda: where)


def test_a_kept_worktree_is_named_in_the_error_and_the_value():
    sp = spawn_mod.Spawner.__new__(spawn_mod.Spawner)
    sp._lock, sp.kept = threading.Lock(), []
    failed = AgentResult(False, text="", error="boom")
    sp._settle(_kept_tree(), failed, call())
    assert failed.error == "boom [changes kept in worktree /w, branch alice/x]" and sp.kept

    closed = {"type": "object", "properties": {"n": {"type": "integer"}}, "additionalProperties": False}
    res = AgentResult(True, value={"n": 1})
    sp._settle(_kept_tree(), res, call(schema=closed))
    assert res.value == {"n": 1}  # the schema allows no other field: only the text names it
    res = AgentResult(True, value={"n": 1})
    sp._settle(_kept_tree(""), res, call(schema=NUMBER))
    assert res.value == {"n": 1} and res.text == ""  # removed: nothing to tell


# ------------------------------------------------------------------------------------------------ worktrees
def test_a_repository_without_commits_gets_no_worktree(workdir):
    _repo(workdir / "probe")  # skips without git
    empty = workdir / "empty"
    empty.mkdir()
    import subprocess

    subprocess.run(["git", "init", "-q"], cwd=empty, check=True)
    with pytest.raises(ToolError, match="at least one commit"):
        _Worktree.add(empty, "x")


def test_a_worktree_git_refuses_to_open(workdir, monkeypatch):
    repo = _repo(workdir / "repo")
    real = spawn_mod._git

    def git(args, cwd):
        if args[:2] == ["worktree", "add"]:
            return 128, "fatal: '" + "x" * 400 + "' is locked"
        return real(args, cwd)

    monkeypatch.setattr(spawn_mod, "_git", git)
    with pytest.raises(ToolError, match="could not open a worktree: x+' is locked") as e:
        _Worktree.add(repo, "x")
    assert len(str(e.value)) < 340  # the end of git's message, not all of it


def test_a_folder_on_another_drive_maps_to_the_worktrees_root(workdir, monkeypatch):
    repo = _repo(workdir / "repo")

    def other_drive(a, b):
        raise ValueError("path is on mount 'D:', start on mount 'C:'")

    monkeypatch.setattr(spawn_mod.os.path, "relpath", other_drive)
    t = _Worktree.add(repo, "x")
    try:
        assert t.cwd == t.path
    finally:
        monkeypatch.undo()
        assert t.finish() == ""


def _tree(tmp_path: Path) -> _Worktree:
    return _Worktree(root=tmp_path / "repo", path=tmp_path / "tree", cwd=tmp_path / "tree", branch="alice/wf-x",
                     base="b" * 40, stash="")


def _fake_git(monkeypatch, answers):
    """answers: the first word(s) of a git command -> (code, output); anything else succeeds with the base commit."""
    def git(args, cwd):
        for key, answer in answers.items():
            if " ".join(a for a in args if not a.startswith("--format")).startswith(key):
                return answer
        return 0, "b" * 40

    monkeypatch.setattr(spawn_mod, "_git", git)


@pytest.mark.parametrize("answers", [
    {"rev-parse HEAD": (128, "fatal: not a git repository")},  # HEAD unreadable
    {"rev-parse refs/heads": (0, "c" * 40)},  # the branch moved on
    {"reflog": (128, "fatal: bad")},  # no reflog to look in
    {"reflog": (0, "c" * 40), "rev-list": (0, "c" * 40)},  # a commit left behind on a detached HEAD
    {"reflog": (0, ""), "rev-parse --verify --quiet refs/stash": (0, "d" * 40)},  # a new stash
    {"reflog": (0, ""), "rev-parse --verify --quiet refs/stash": (1, ""), "ls-files": (0, "S a.txt")},  # skip-worktree
    {"reflog": (0, ""), "rev-parse --verify --quiet refs/stash": (1, ""), "ls-files": (0, "h a.txt")},  # assume-unchanged
    {"reflog": (0, ""), "rev-parse --verify --quiet refs/stash": (1, ""), "ls-files": (0, "H a.txt"),
     "-c core.quotepath=false status": (128, "fatal")},  # status failed
])
def test_a_worktree_counts_as_changed_when_in_doubt(tmp_path, monkeypatch, answers):
    _fake_git(monkeypatch, answers)
    assert _tree(tmp_path).changed()


def test_a_clean_worktree_that_git_will_not_remove(tmp_path, monkeypatch):
    clean = {"reflog": (0, ""), "rev-parse --verify --quiet refs/stash": (1, ""), "ls-files": (0, "H a.txt"),
             "-c core.quotepath=false status": (0, "!! pkg/__pycache__/\n"), "worktree remove": (1, "busy")}
    _fake_git(monkeypatch, clean)
    t = _tree(tmp_path)
    assert not t.changed()
    t.path.mkdir()
    assert t.finish() == f"unchanged worktree could not be removed: {t.path}"
    t.path.rmdir()
    assert t.finish() == ""  # gone anyway


def test_a_worktree_that_git_cannot_judge_is_kept(tmp_path, monkeypatch):
    def broken(args, cwd):
        raise ToolError("git is not installed")

    monkeypatch.setattr(spawn_mod, "_git", broken)
    t = _tree(tmp_path)
    assert t.finish() == f"changes kept in worktree {t.path}, branch alice/wf-x"
