"""Edge paths of skills/agent definitions (YAML lists in front matter, unreadable files, save/delete errors, the
model a definition names) and of subagents (live status, permission questions, a crashing turn, resume and restore
from a damaged session file)."""

from __future__ import annotations

import threading
from types import SimpleNamespace as NS

import pytest

from alice import skills, subagents
from alice.tools.base import ToolContext, ToolError
from tests.conftest import make_config
from tests.test_agent import make_agent


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    monkeypatch.setattr(skills, "alice_home", lambda: h)
    return h


# ------------------------------------------------------------------------------------------------ front matter
def test_yaml_tool_lists_are_read_as_tool_names(home, workdir):
    folder = workdir / ".claude" / "agents"
    folder.mkdir(parents=True)
    (folder / "reviewer.md").write_text("---\nname: reviewer\ndescription: reads only\ntools:\n  - read_file\n"
                                        "  - \"grep\"  # search\nmodel: brain\n---\nReview it.", encoding="utf-8")
    (folder / "inline.md").write_text("---\ndescription: d\ntools: [read_file, 'glob', ]\n---\nGo.",
                                      encoding="utf-8")
    agents = skills.load_agents(workdir)
    # The block list used to come back as no tools at all, which spawn() takes as every tool.
    assert agents["reviewer"].tools == ["read_file", "grep"] and agents["reviewer"].model == "brain"
    assert agents["inline"].tools == ["read_file", "glob"]


def test_front_matter_keeps_plain_values_and_empty_keys():
    meta, body = skills.front_matter("---\ndescription: a: b # note\nempty:\nname: 'x'\n---\n\nBody\n")
    assert meta == {"description": "a: b", "empty": "", "name": "x"} and body == "Body"
    assert skills.front_matter("no front matter") == ({}, "no front matter")
    assert skills.front_matter("---\nname: x\nnever closed") == ({}, "---\nname: x\nnever closed")


# ------------------------------------------------------------------------------------------------ loading
def test_unreadable_files_are_skipped(home, workdir, monkeypatch):
    sk = home / "skills" / "one"
    sk.mkdir(parents=True)
    (sk / "SKILL.md").write_text("---\nname: one\n---\nFirst line\nmore", encoding="utf-8")
    ag = home / "agents"
    ag.mkdir(parents=True)
    (ag / "bad.md").write_text("---\nmax_steps: lots\n---\nPrompt line", encoding="utf-8")
    loaded = skills.load_agents()
    assert loaded["bad"].max_steps == 40 and loaded["bad"].description == "Prompt line"
    assert skills.load_skills()["one"].description == "First line"
    assert skills.agents_note() == "Custom subagents (task tool, agent=<name>): bad: Prompt line"

    real = type(sk / "SKILL.md").read_text

    def read_text(self, *a, **k):
        if self.suffix == ".md":
            raise OSError("locked")
        return real(self, *a, **k)

    monkeypatch.setattr(type(sk / "SKILL.md"), "read_text", read_text)
    assert skills.load_skills() == {} and skills.load_agents() == {}
    assert skills.skills_prompt() == "" and skills.agents_note() == ""


def test_skill_files_stop_at_the_limit(home):
    sk = home / "skills" / "many"
    sk.mkdir(parents=True)
    (sk / "SKILL.md").write_text("x", encoding="utf-8")
    for i in range(5):
        (sk / f"f{i}.txt").write_text("x", encoding="utf-8")
    (sk / ".hidden").write_text("x", encoding="utf-8")
    s = skills.load_skills()["many"]
    assert s.files(limit=3) == ["f0.txt", "f1.txt", "f2.txt"] and ".hidden" not in s.files()


# ------------------------------------------------------------------------------------------------ save / delete
def test_save_agent_checks_and_writes_the_model(home, workdir):
    with pytest.raises(ValueError):
        skills.save_agent("ok", "", "prompt")
    with pytest.raises(ValueError):
        skills.save_agent("ok", "desc", "prompt", where="project")  # no project folder
    a = skills.save_agent("writer", "  writes   tests ", "Do it.", model=" b:v ", max_steps=999)
    assert a.path == home / "agents" / "writer.md" and a.model == "b:v" and a.max_steps == 200
    assert a.description == "writes tests" and "model: b:v" in a.path.read_text(encoding="utf-8")
    assert skills.delete_agent("WRITER") == a.path and not a.path.exists()
    with pytest.raises(ValueError, match="writer"):
        skills.delete_agent("writer")


# ------------------------------------------------------------------------------------------------ spawn
def test_spawn_with_a_role_name_and_a_router_that_cannot_list_the_chain(workdir, monkeypatch):
    agent, _, _ = make_agent(["x"], workdir)
    child = skills.spawn(agent, skills.AgentDef(name="r", description="d", prompt="p", model="fast"))
    assert child.role == "fast"
    monkeypatch.setattr(type(agent.router), "chain", lambda self, role: (_ for _ in ()).throw(KeyError(role)))
    child = skills.spawn(agent, skills.AgentDef(name="k", description="d", prompt="p", model="b:v"))
    assert child.role == "agent:k" and child.router.role_overrides["agent:k"] == ["b:v"]


# ------------------------------------------------------------------------------------------------ SubUI
def _sub(**kw):
    return subagents.Sub(id="a1", label="scan", prompt="p", **kw)


def test_subui_publishes_at_most_every_interval_and_survives_a_broken_bus(monkeypatch):
    sent = []
    ui = subagents.SubUI(_sub(), None, sent.append)
    clock = iter([100.0, 100.1, 101.0, 102.0])
    monkeypatch.setattr(subagents.time, "monotonic", lambda: next(clock))
    ui.changed()
    ui.changed()  # too soon after the first
    ui.changed(force=True)
    assert len(sent) == 2 and sent[0]["type"] == "subagent" and sent[0]["id"] == "a1"

    def broken(ev):
        raise RuntimeError("bus closed")

    ui.publish = broken
    ui.changed(force=True)  # must not raise
    assert subagents.SubUI(_sub(), None, None).anything("x") is None


def test_subui_permission_without_a_parent_question_is_no():
    assert subagents.SubUI(_sub(), NS(), None).ask_permission("shell", "rm", "exec") == "n"


def test_live_events_go_to_the_session_bus(workdir):
    got = []
    parent = NS(ui=NS(bus=NS(publish=got.append)))
    ctx = ToolContext(cwd=workdir, config=make_config({"brain": ["a:m"]}))
    ctx.state["session_id"] = "s7"
    ui = subagents._make_ui(_sub(), parent, ctx)
    ui.changed(force=True)
    assert got and got[0]["sid"] == "s7"


# ------------------------------------------------------------------------------------------------ running
def test_crash_inside_run_turn_is_reported(workdir, monkeypatch):
    agent, _, _ = make_agent(["x"], workdir)

    def boom(self, text, max_steps=None):
        raise RuntimeError("kaboom")

    monkeypatch.setattr(type(agent), "run_turn", boom)
    sub = subagents.start(agent, agent.ctx, "x")
    sub.thread.join(5)
    assert sub.status == "failed" and sub.result == "alt ajan hata verdi: kaboom"


def test_finished_subagents_beyond_keep_are_forgotten(workdir, monkeypatch):
    agent, _, _ = make_agent(["x"] * 10, workdir)
    monkeypatch.setattr(subagents, "KEEP", 1)
    subs = subagents.registry(agent.ctx)
    subs.update({"old1": _sub(status="done"), "old2": _sub(status="done")})
    sub = subagents.start(agent, agent.ctx, "x")
    sub.thread.join(5)
    assert "old1" not in subs and "old2" in subs and sub.id in subs


def test_wait_stops_the_subagent_when_the_chat_is_cancelled():
    stopped = threading.Event()
    child = NS(stop=stopped.set)
    sub = _sub(child=child)
    sub.thread = threading.Thread(target=lambda: stopped.wait(5))
    sub.thread.start()
    subagents.wait(sub, lambda: True)
    assert stopped.is_set() and not sub.thread.is_alive()
    assert not subagents.stop(_sub(status="done", child=child))


def test_resume_without_a_parent_keeps_the_old_status(workdir):
    ctx = ToolContext(cwd=workdir, config=make_config({"brain": ["a:m"]}))
    subagents.restore(ctx, [{"id": "a2", "status": "done"}])
    with pytest.raises(ToolError, match="can't be continued"):
        subagents.resume(ctx, "a2", "more")
    assert subagents.registry(ctx)["a2"].status == "done"
    subagents.registry(ctx)["a2"].status = "running"
    with pytest.raises(ToolError, match="still running"):
        subagents.resume(ctx, "a2", "more")


# ------------------------------------------------------------------------------------------------ restore
def test_restore_skips_damaged_rows_and_keeps_numbering(workdir):
    ctx = ToolContext(cwd=workdir, config=make_config({"brain": ["a:m"]}))
    subagents.restore(ctx, [
        "not a row", {"label": "no id"},
        {"id": "a5", "max_steps": "many"},                     # used to stop the whole restore
        {"id": "x-1", "status": "done", "history": [{"q": "q1"}, "junk"], "messages": [{"role": "user"}, 3]},
        {"id": "a4", "status": "failed", "steps": 3},
    ])
    subs = subagents.registry(ctx)
    assert list(subs) == ["x-1", "a4"]
    assert subs["x-1"].history == [{"q": "q1", "a": ""}] and subs["x-1"].history_messages == [{"role": "user"}]
    assert subs["x-1"].snapshot()["history"] == [{"q": "q1", "a": ""}]
    assert subagents._next_id(ctx) == "a5"
