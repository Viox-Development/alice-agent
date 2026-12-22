"""What the parent picks for a new subagent: permission mode capped by its own (#1005), thinking level, working folder
or git worktree (#1005), and a model from its own family sized to the job (#1006)."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from alice import child_permissions as cp
from alice import subagents
from alice.agent import Agent, NullUI
from alice.permissions import Permissions
from alice.providers import order, picker
from alice.providers.router import Router
from alice.tools import all_tools
from alice.tools.base import ToolContext, ToolError
from tests.conftest import FakeProvider, make_config, tool_call

CLAUDE = ["a:claude-opus-5", "a:claude-sonnet-5", "a:claude-haiku-5"]
GPT = ["a:gpt-5", "a:gpt-5-mini"]


def _parent(workdir, brain=CLAUDE[0], mode="auto", extra=(), script=None):
    """A parent whose brain is `brain`; every model in CLAUDE and GPT (and `extra`) can be picked. The fake model answers
    "<model> did it" so a test can see which model a child used."""
    roles = {"brain": [brain], "fast": [r for r in CLAUDE + GPT + list(extra) if r != brain], "vision": [brain]}
    cfg = make_config(roles, auto_models=False)

    def answer(model, messages, tools, **kw):
        return f"{model} did it"

    prov = FakeProvider("a", script or answer)
    router = Router(cfg, provider_factory=lambda pc: prov, sleep=lambda s: None)
    ctx = ToolContext(cwd=workdir, config=cfg, router=router)
    agent = Agent(cfg, router, all_tools(), ctx, Permissions(mode), NullUI(), system_prompt="sys")
    ctx.state["agent"] = agent
    return agent, prov


def _start(agent, prompt="find the bug", **opts):
    sub = subagents.start(agent, agent.ctx, prompt, options=subagents.Options(**opts))
    sub.thread.join(5)
    return sub


# ------------------------------------------------------------------ family and size
@pytest.mark.parametrize(("ref", "fam"), [
    ("claude:claude-opus-5", "claude"), ("cliproxy:claude-sonnet-5", "claude"),
    ("openrouter:anthropic/claude-haiku-5", "claude"), ("chatgpt:gpt-5", "gpt"), ("openai:o3-mini", "gpt"),
    ("gemini:gemini-3.1-pro", "gemini"), ("groq:llama-4-scout", "llama"), ("x:north-mini-code", "north"),
    ("plain-name", "plain")])
def test_family_reads_the_model_name_whatever_serves_it(ref, fam):
    assert picker.family(ref) == fam


def test_size_follows_the_name():
    assert [order.size(r) for r in CLAUDE] == [2, 1, 0]
    assert [order.size(r) for r in GPT] == [2, 0]


@pytest.mark.parametrize(("brain", "want", "first"), [
    (CLAUDE[0], "small", "a:claude-haiku-5"), (CLAUDE[0], "medium", "a:claude-sonnet-5"),
    (CLAUDE[2], "large", "a:claude-opus-5"), (GPT[0], "small", "a:gpt-5-mini"),
    (GPT[1], "large", "a:gpt-5"),
    (GPT[0], "medium", "a:gpt-5"),  # no mid-size GPT: the nearest size, the larger one on a tie
])
def test_size_words_pick_from_the_parents_family(workdir, brain, want, first):
    agent, prov = _parent(workdir, brain=brain)
    sub = _start(agent, model=want)
    chain = sub.child.router.chain(sub.child.role)
    assert chain[0] == first
    assert all(picker.family(r) == picker.family(brain) for r in chain[:2])
    assert sub.result == f"{first.split(':')[1]} did it"  # the child really talked to that model
    assert f"model {first} ({want})" in sub.setup
    assert sub.id not in agent.router.role_overrides and "sub:a1" not in agent.router.role_overrides


def test_family_chain_falls_back_to_the_parents_order(workdir):
    agent, _ = _parent(workdir)
    chain = picker.family_chain(agent.router, "a:mystery-1", "small", fallback=["a:claude-opus-5"])
    assert chain == ["a:mystery-1", "a:claude-opus-5"]


def test_model_follows_the_model_that_served_the_parent_last(workdir):
    agent, _ = _parent(workdir)
    agent.router.last_ref["brain"] = "a:gpt-5"  # the chat moved to GPT from the menu
    sub = _start(agent, model="small")
    assert sub.child.router.chain(sub.child.role)[0] == "a:gpt-5-mini"


def test_model_auto_role_and_reference(workdir):
    agent, _ = _parent(workdir)
    assert _start(agent, "rename the files", model="auto").child.router.chain("sub:a1")
    assert _start(agent, model="fast").child.router.chain("sub:a2")[0] == "a:claude-sonnet-5"
    assert _start(agent, model="a:gpt-5").child.router.chain("sub:a3")[0] == "a:gpt-5"
    with pytest.raises(ToolError, match="no model 'nonsense'"):
        _start(agent, model="nonsense")


def test_model_with_nothing_to_offer_is_refused(workdir, monkeypatch):
    agent, _ = _parent(workdir)
    monkeypatch.setattr(type(agent.router), "_role_chain", lambda self, role: [])
    with pytest.raises(ToolError, match="no model available"):
        _start(agent, model="auto")


def test_thinking_level_is_the_childs_alone(workdir):
    agent, _ = _parent(workdir)
    sub = _start(agent, thinking="high")
    assert sub.child.router.thinking_level(sub.child.role) == "high"
    assert sub.child.router.chain(sub.child.role) == agent.router.chain("brain")  # the parent's model
    assert "sub:a1" not in agent.router.thinking_overrides and "thinking high" in sub.setup


def test_bad_mode_or_thinking_is_refused_before_anything_starts(workdir):
    agent, _ = _parent(workdir)
    with pytest.raises(ToolError, match="permission_mode"):
        subagents.start(agent, agent.ctx, "x", options=subagents.Options(permission_mode="root"))
    with pytest.raises(ToolError, match="thinking"):
        subagents.start(agent, agent.ctx, "x", options=subagents.Options(thinking="extreme"))
    assert subagents.registry(agent.ctx) == {}


# ------------------------------------------------------------------ permission mode
@pytest.mark.parametrize(("mode", "ceiling", "out"), [
    ("yolo", "auto", "auto"), ("ask", "auto", "ask"), ("auto", "plan", "plan"), ("yolo", "yolo", "yolo"),
    ("ask", "weird", "ask")])
def test_capped(mode, ceiling, out):
    assert subagents.capped(mode, ceiling) == out


def test_child_mode_is_capped_by_the_parent_and_follows_it(workdir):
    agent, _ = _parent(workdir, mode="auto")
    sub = _start(agent, permission_mode="yolo")
    assert sub.child.permissions.mode == "auto"
    assert "permission mode auto (asked for yolo, capped at the parent's auto)" in sub.setup
    agent.permissions.mode = "ask"  # the user lowers the parent: the child follows
    assert sub.child.permissions.mode == "ask"
    agent.permissions.mode = "yolo"  # raising the parent gives the child no more than it asked for
    assert sub.child.permissions.mode == "yolo"
    agent.permissions.always_allow.add("run_command")
    assert "run_command" in sub.child.permissions.always_allow  # "always" stays the main session's
    sub.child.permissions.mode = "plan"
    assert sub.child.permissions.mode == "plan" and sub.child.permissions.before_plan == "yolo"


def test_plan_child_cannot_write(workdir):
    def script(model, messages, tools, **kw):
        if messages[-1]["role"] == "tool":
            return messages[-1]["content"]
        return tool_call("write_file", {"path": "x.txt", "content": "1"})

    agent, _ = _parent(workdir, script=script)
    sub = _start(agent, permission_mode="plan")
    assert "plan mode" in sub.result and not (workdir / "x.txt").exists()


def test_a_yolo_parent_still_judges_a_child_it_started_in_ask_mode(workdir):
    agent, _ = _parent(workdir, mode="yolo")
    assert cp.route(agent, "ask") == "model" and cp.route(agent, "auto") == cp.ALLOW
    agent.router = None
    assert cp.route(agent, "ask") == cp.ALLOW  # no model to judge: yolo stands


def test_subagent_ui_passes_its_own_mode(workdir):
    seen = []

    def script(model, messages, tools, **kw):
        if messages[0]["content"].startswith("You are ALICE, the parent agent"):
            seen.append(model)
            return '{"decision": "allow", "reason": "fine"}'
        return "ok"

    agent, _ = _parent(workdir, mode="yolo", script=script)
    sub = _start(agent, permission_mode="ask")
    assert sub.child.ui.ask_permission("write_file", "a.py", "write") == "y"
    assert seen  # the parent's model judged it
    other = _start(agent)
    assert other.child.ui.ask_permission("write_file", "a.py", "write") == "y" and len(seen) == 1


# ------------------------------------------------------------------ working folder and worktree
def test_cwd_inside_the_parents_folder(workdir):
    (workdir / "pkg").mkdir()
    agent, _ = _parent(workdir)
    sub = _start(agent, cwd="pkg")
    assert sub.child.ctx.cwd == (workdir / "pkg").resolve() and agent.ctx.cwd == workdir
    assert sub.workdir == str((workdir / "pkg").resolve())
    assert sub.setup[0] == f"works in {(workdir / 'pkg').resolve()}"


def test_cwd_outside_needs_a_yolo_parent(workdir, tmp_path):
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    agent, _ = _parent(workdir)
    with pytest.raises(ToolError, match="inside the working folder"):
        _start(agent, cwd=str(outside))
    with pytest.raises(ToolError, match="not a folder"):
        _start(agent, cwd="missing")
    agent.permissions.mode = "yolo"
    assert _start(agent, cwd=str(outside)).child.ctx.cwd == outside.resolve()


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=True).stdout.strip()


@pytest.mark.skipif(shutil.which("git") is None, reason="git yok")
def test_worktree_gives_the_child_its_own_branch(workdir):
    _git(workdir, "init", "-q")
    _git(workdir, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "init")
    (workdir / "pkg").mkdir()
    seen = []

    def script(model, messages, tools, **kw):
        seen.append(messages[-1]["content"])
        return "ok"

    agent, _ = _parent(workdir, script=script)
    sub = _start(agent, "fix it", worktree=True, cwd="pkg")
    where = sub.child.ctx.cwd
    assert where.name == "pkg" and where.parent.parent.name == "worktrees"
    branch = _git(where.parent, "rev-parse", "--abbrev-ref", "HEAD")
    assert branch.startswith("alice/sub-a1-") and f"branch {branch}" in sub.setup[0]
    assert f"Your working folder is {where}, a git worktree on branch {branch}" in seen[0]
    assert _git(workdir, "status", "--porcelain") == ""  # the user's copy is untouched


@pytest.mark.skipif(shutil.which("git") is None, reason="git yok")
def test_worktree_outside_a_repository_or_on_a_taken_branch_is_refused(workdir, monkeypatch):
    agent, _ = _parent(workdir)
    with pytest.raises(ToolError, match="git repository"):
        _start(agent, worktree=True)
    _git(workdir, "init", "-q")  # no commit yet: there is no HEAD to branch from
    with pytest.raises(ToolError, match="could not open the worktree"):
        _start(agent, worktree=True)

    def broken(*a, **k):
        raise OSError("no git")

    monkeypatch.setattr("alice.team._git", broken)
    with pytest.raises(ToolError, match="worktree needs git"):
        _start(agent, worktree=True)


# ------------------------------------------------------------------ the task tool, resume, saved chats
def test_task_tool_passes_the_options_and_reports_them(workdir):
    def script(model, messages, tools, **kw):
        last = messages[-1]
        if last["role"] == "user" and last["content"] == "count files":
            return f"{model} counted"
        if last["role"] == "tool":
            return last["content"]
        return tool_call("task", {"prompt": "count files", "name": "counter", "model": "small",
                                  "permission_mode": "plan", "thinking": "off"})

    agent, _ = _parent(workdir, script=script)
    out = agent.run_turn("go")
    assert out.startswith("[subagent a1 · counter, 0 steps] (permission mode plan; model a:claude-haiku-5 (small); "
                          "thinking off)\nclaude-haiku-5 counted")


def test_task_tool_background_mentions_the_setup_and_resume_refuses_new_options(workdir):
    agent, _ = _parent(workdir)
    tool = agent.tools["task"]
    res = tool.run(agent.ctx, "look around", background=True, model="medium")
    assert "running in the background (model a:claude-sonnet-5 (medium))" in res.text
    subagents.registry(agent.ctx)["a1"].thread.join(5)
    with pytest.raises(ToolError, match="set when a subagent starts"):
        tool.run(agent.ctx, "more", id="a1", model="large")


def test_saved_subagent_comes_back_with_its_model_mode_and_folder(workdir):
    (workdir / "pkg").mkdir()
    agent, _ = _parent(workdir)
    sub = _start(agent, model="small", permission_mode="ask", thinking="low", cwd="pkg")
    rows = subagents.export(agent.ctx)
    assert rows[0]["options"] == {"model": "small", "permission_mode": "ask", "thinking": "low"}
    fresh, _ = _parent(workdir)
    subagents.restore(fresh.ctx, rows)
    back = subagents.resume(fresh.ctx, sub.id, "go on")
    back.thread.join(5)
    assert back.child.router.chain(back.child.role)[0] == "a:claude-haiku-5"
    assert back.child.permissions.mode == "ask" and back.child.ctx.cwd == (workdir / "pkg").resolve()
    assert back.child.router.thinking_level(back.child.role) == "low"


def test_restore_drops_unknown_options(workdir):
    agent, _ = _parent(workdir)
    subagents.restore(agent.ctx, [{"id": "a4", "options": {"model": "small", "evil": "x", "thinking": ""},
                                   "workdir": "/gone"}, {"id": "a5", "options": "not a dict"}])
    subs = subagents.registry(agent.ctx)
    assert subs["a4"].options == {"model": "small"} and subs["a5"].options == {}
    back = subagents.resume(agent.ctx, "a4", "go")  # the saved folder is gone: the parent's folder
    back.thread.join(5)
    assert back.child.ctx.cwd == workdir


def test_options_apply_to_a_custom_agent_too(workdir):
    from alice import skills

    skills.save_agent("scout", "looks around", "You look around.", [], "nope", 10, "project", workdir)
    agent, _ = _parent(workdir)
    sub = subagents.start(agent, agent.ctx, "look", kind="scout", options=subagents.Options(model="small"))
    sub.thread.join(5)
    assert sub.child.role == "sub:a1" and sub.child.router.chain("sub:a1")[0] == "a:claude-haiku-5"
    assert sub.result == "claude-haiku-5 did it"


def test_size_word_without_a_parent_model_is_refused(workdir):
    agent, _ = _parent(workdir)
    agent.role = "ghost"  # a role the config doesn't define: the parent has no model to take the family from
    with pytest.raises(ToolError, match="no model 'small'"):
        _start(agent, model="small")
