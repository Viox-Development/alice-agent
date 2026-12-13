"""The memory, subagents and projects tools in alice/tools/meta.py, each with a fake behind it: a fake memory object,
fake subagents in the chat's registry (no model runs) and a fake project list (no disk scan)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from alice import projects as pj
from alice import subagents
from alice.projects import Project
from alice.subagents import Sub
from alice.tools import meta
from alice.tools.base import ToolContext, ToolError
from tests.conftest import make_config


@pytest.fixture
def ctx(workdir):
    return ToolContext(cwd=workdir, config=make_config({"brain": ["a:m"]}))


# ================================================================== memory
def rec(name: str, scope: str = "genel", rel: str = "", links=()):
    return SimpleNamespace(key=f"{scope}:{name}", rel=rel or f"{name}.md", path=f"/notes/{name}.md", links=list(links),
                           render=lambda limit=1800: f"# {name}\nbody of {name}",
                           manifest_line=lambda: f"- [{name}]({name}.md) — about {name}")


class FakeBook:
    def __init__(self, scope="genel", notes=(), aliases=None):
        self.scope, self.root = scope, f"/notes/{scope}"
        self.notes = list(notes)
        self.aliases = aliases or {}
        self.logged: list[str] = []
        self.restored: list[str] = []

    def scan(self):
        return self.notes

    def resolve_alias(self, name):
        return self.aliases.get(name)

    def append_log(self, note):
        self.logged.append(note)
        return f"{self.root}/logs/today.md"

    def backups(self):
        return ["20261210-120000", "20261201-090000"]

    def restore(self, backup):
        if backup not in self.backups():
            raise ValueError(f"no backup named {backup}")
        self.restored.append(backup)
        return 7


class FakeMemory:
    """Records every call the tool makes and answers with fixed values."""

    def __init__(self):
        self.calls: list[tuple] = []
        self.book_ = FakeBook(notes=[rec("efe"), rec("staj")], aliases={"gravity": rec("efe", links=["nehir"])})
        self.save_error: Exception | None = None
        self.bumped = 0

    def save_note(self, name, description, type, content, **kw):  # noqa: A002
        self.calls.append(("save_note", name, description, type, content, kw))
        if self.save_error is not None:
            raise self.save_error
        return rec(name or "untitled", rel=f"{kw.get('category') or 'root'}/{name}.md"), name != "existing"

    def update(self, key, text, cwd=None):
        self.calls.append(("update", key, text))
        return key == "existing"

    def remember(self, text, kind="fact", source="", cwd=None, scope="genel"):
        self.calls.append(("remember", text, kind, source, scope))
        return "genel:remembered", "again" not in text

    def delete_note(self, key, cwd=None):
        self.calls.append(("delete_note", key))
        return rec(key) if key != "missing" else None

    def forget_matching(self, query, cwd=None):
        self.calls.append(("forget_matching", query))
        if query == "coffee":
            return [rec("coffee")], []
        if query == "jets":
            return [], [rec("rafale"), rec("f16")]
        return [], []

    def find_note(self, name, cwd=None):
        return (self.book_, rec(name)) if name in ("efe", "staj") else (None, None)

    def books(self, cwd=None):
        return [self.book_, FakeBook("proje")]

    def book(self, scope="genel", cwd=None):
        self.calls.append(("book", scope))
        return self.book_

    def export_markdown(self, cwd=None):
        return "# All notes\n- efe\n- staj"

    def search_notes(self, query, cwd=None):
        self.calls.append(("search_notes", query))
        return [rec("efe")] if query == "efe" else []

    def dream(self, force=False, cwd=None):
        self.calls.append(("dream", force))
        return ["merged two notes"] if force else []

    def _bump(self):
        self.bumped += 1

    def search_chats(self, query, after=None, before=None):
        self.calls.append(("search_chats", query, after, before))
        return f"chats about {query}"

    def recent_chats(self, n, after=None, before=None):
        self.calls.append(("recent_chats", n, after, before))
        return f"last {n} chats"

    def add_followup(self, note, day, kind):
        self.calls.append(("add_followup", note, day, kind))
        return 4

    def followups(self):
        return [SimpleNamespace(line=lambda: "#4 ask about the exam (2026-12-20)")]

    def done_followup(self, fid):
        self.calls.append(("done_followup", fid))
        return SimpleNamespace(text="ask about the exam") if fid == 4 else None


@pytest.fixture
def mem(ctx):
    m = FakeMemory()
    ctx.state["memory"] = m
    return m


def run(ctx, **args):
    return meta.Memory().run(ctx, **args)


# ================================================================== subagents
class FakeChild:
    def __init__(self):
        self.stopped = False

    def stop(self):
        self.stopped = True


def add_sub(ctx, sid, status="running", child=None, **kw):
    sub = Sub(id=sid, label=kw.pop("label", f"job {sid}"), prompt="do it", status=status, child=child, **kw)
    subagents.registry(ctx)[sid] = sub
    return sub


def test_subagents_list_empty(ctx):
    assert meta.SubagentsTool().run(ctx, action="list").text == "no subagents in this chat"


def test_subagents_list_shows_status_progress_and_results(ctx):
    add_sub(ctx, "a1", steps=3, last="reading files", child=FakeChild())
    add_sub(ctx, "a2", status="done", steps=9, last="ignored when done", result="r" * 300)
    add_sub(ctx, "a3", status="failed", steps=1)
    lines = meta.SubagentsTool().run(ctx, action="list").text.split("\n")
    assert lines[0] == "a1 [running] job a1 · 3 steps · son: reading files"
    assert lines[1] == "a2 [done] job a2 · 9 steps"
    assert lines[2] == "   result: " + "r" * 200
    assert lines[3] == "a3 [failed] job a3 · 1 steps"


def test_subagents_stop_a_running_one(ctx):
    child = FakeChild()
    add_sub(ctx, "a1", child=child)
    assert meta.SubagentsTool().run(ctx, action="stop", id=" a1 ").text == "a1 is stopping"
    assert child.stopped


def test_subagents_stop_one_that_is_not_running(ctx):
    child = FakeChild()
    add_sub(ctx, "a2", status="done", child=child)
    assert meta.SubagentsTool().run(ctx, action="stop", id="a2").text == "a2 is not running"
    assert not child.stopped


def test_subagents_stop_unknown(ctx):
    with pytest.raises(ToolError, match="no such subagent: a9"):
        meta.SubagentsTool().run(ctx, action="stop", id="a9")


# ================================================================== projects
PROJECTS = [
    Project("alice-agent", "/code/alice-agent", "python", ["Python"], remote="github.com/x/alice-agent", active=300.0),
    Project("rafale-sim", "/code/rafale-sim", "unity", ["C#"], active=200.0),
    Project("alice-notes", "/code/alice-notes", "node", ["JavaScript"], active=100.0),
]


@pytest.fixture
def fake_projects(monkeypatch):
    calls = []
    monkeypatch.setattr(pj, "get", lambda cfg=None, background=True: calls.append(background) or list(PROJECTS))
    monkeypatch.setattr(pj, "info", lambda p: f"details of {p.name}")
    return calls


def lines_of(text: str) -> list[str]:
    return [line for line in text.splitlines() if line.strip()]


def test_projects_list(ctx, fake_projects):
    out = lines_of(meta.Projects().run(ctx, action="list").text)
    assert len(out) == 3 and out[0].startswith("- alice-agent") and out[1].startswith("- rafale-sim")
    assert fake_projects == [False]  # waits for the list instead of answering empty


def test_projects_find(ctx, fake_projects):
    out = lines_of(meta.Projects().run(ctx, action="find", query="alice").text)
    assert [line.split()[1] for line in out] == ["alice-agent", "alice-notes"]  # newest activity first


def test_projects_info_names_the_other_candidates(ctx, fake_projects):
    assert meta.Projects().run(ctx, action="info", query="alice").text == \
        "details of alice-agent\nOther candidates: alice-notes"
    assert meta.Projects().run(ctx, action="info", query="unity").text == "details of rafale-sim"


def test_projects_no_match_lists_the_recent_ones(ctx, fake_projects):
    r = meta.Projects().run(ctx, action="find", query="kotlin").text
    assert r.startswith("no project matches 'kotlin'. Most recently worked on:") and "- rafale-sim" in r


def test_projects_find_needs_a_query(ctx, fake_projects):
    with pytest.raises(ToolError, match="info needs query"):
        meta.Projects().run(ctx, action="info")


def test_projects_none_found(ctx, monkeypatch):
    monkeypatch.setattr(pj, "get", lambda cfg=None, background=True: [])
    assert meta.Projects().run(ctx, action="list").text.startswith("no projects found")


def test_projects_rescan(ctx, monkeypatch):
    many = [Project(f"p{i}", f"/code/p{i}") for i in range(20)]
    monkeypatch.setattr(pj, "refresh", lambda cfg=None: many)
    out = meta.Projects().run(ctx, action="rescan").text.splitlines()
    assert out[0] == "20 proje bulundu:" and len(out) == 16  # the first 15 are listed
