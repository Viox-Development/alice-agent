"""The memory, subagents and projects tools in alice/tools/meta.py, each with a fake behind it: a fake memory object,
fake subagents in the chat's registry (no model runs) and a fake project list (no disk scan)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from alice import projects as pj
from alice import subagents
from alice.memdir import MemoryFull
from alice.projects import Project
from alice.subagents import Sub
from alice.tools import meta
from alice.tools.base import READ, WRITE, ToolContext, ToolError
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


def test_memory_off_is_an_error(ctx, monkeypatch):
    from alice import memory

    monkeypatch.setattr(memory, "shared_memory", lambda cfg=None, router=None: None)
    with pytest.raises(ToolError, match="memory is off"):
        run(ctx, action="list")


def test_memory_risk_and_summary():
    t = meta.Memory()
    assert t.risk_for({"action": "save"}) == READ and t.risk_for({"action": "read"}) == READ
    assert {t.risk_for({"action": a}) for a in ("delete", "forget", "restore")} == {WRITE}
    assert t.summary({"action": "save", "name": "efe"}) == "save efe"
    assert t.summary({"action": "done", "id": 4}) == "done 4"
    assert t.summary({"action": "dream"}) == "dream"


def test_memory_save_new_and_existing(ctx, mem):
    r = run(ctx, action="save", name="efe", description="Close friend", content="Plays games.", category="people",
            aliases="gravity, gravityy")
    assert r.text == "saved: genel:efe (people/efe.md)"
    _, name, desc, typ, content, kw = mem.calls[0]
    assert (name, desc, content) == ("efe", "Close friend", "Plays games.")
    assert kw["source"] == "araç" and kw["category"] == "people" and kw["aliases"] == ["gravity", "gravityy"]
    assert kw["scope"] == "genel" and ctx.state["memory_wrote"] is True
    assert run(ctx, action="save", name="existing", content="new body").text.startswith("updated: genel:existing")


def test_memory_save_maps_old_types_and_keeps_profile_in_you(ctx, mem):
    run(ctx, action="save", name="alice", type="project", content="Python agent", aliases=["", " a "])
    assert mem.calls[-1][5]["category"] == "areas" and mem.calls[-1][5]["aliases"] == ["a"]
    run(ctx, action="save", name="Preferences", category="topics", content="Short answers")
    assert mem.calls[-1][5]["category"] == "you"  # the profile and preferences notes always sit in the root


def test_memory_save_without_content_is_an_error(ctx, mem):
    with pytest.raises(ToolError, match="save needs content"):
        run(ctx, action="save", name="efe")
    assert not mem.calls


@pytest.mark.parametrize("error", [MemoryFull("the index is full"), ValueError("empty note")])
def test_memory_save_errors_become_tool_errors(ctx, mem, error):
    mem.save_error = error
    with pytest.raises(ToolError, match=str(error)):
        run(ctx, action="save", name="efe", content="x")


def test_memory_old_update_and_add(ctx, mem):
    assert run(ctx, action="update", name="existing", note="Lives in Ankara").text == "updated"
    assert run(ctx, action="update", id=12, note="x").text == "no such note"
    assert mem.calls[1] == ("update", "12", "x")
    assert run(ctx, action="add", note="Likes jets", kind="preference").text == "saved: genel:remembered"
    assert mem.calls[-1] == ("remember", "Likes jets", "preference", "araç", "genel")
    assert run(ctx, action="add", text="Likes jets again").text == "similar note updated: genel:remembered"
    with pytest.raises(ToolError, match="add needs note"):
        run(ctx, action="add")


def test_memory_delete_by_name_and_missing(ctx, mem):
    assert run(ctx, action="delete", name="efe").text == "deleted (to the trash): genel:efe"
    assert run(ctx, action="forget", id="missing").text == "no such note: missing"
    assert ctx.state["memory_wrote"] is True


def test_memory_delete_by_query(ctx, mem):
    assert run(ctx, action="forget", query="coffee").text == "deleted (to the trash): genel:coffee"
    unsure = run(ctx, action="delete", note="jets").text
    assert unsure.startswith("not sure which one, deleted none") and "rafale" in unsure and "f16" in unsure
    assert run(ctx, action="delete", query="nothing").text == "no matching note"
    # A numeric id is not a note name: it goes to the query path, which needs a query.
    with pytest.raises(ToolError, match="delete needs name or query"):
        run(ctx, action="delete", id=3)


def test_memory_read_by_name_nickname_and_all(ctx, mem):
    r = run(ctx, action="read", name="staj").text
    assert r.startswith("# staj\nbody of staj") and "(file: /notes/staj.md)" in r
    nick = run(ctx, action="read", name="gravity").text
    assert "# efe" in nick and "linked notes: [[nehir]]" in nick
    assert run(ctx, action="read").text == "# All notes\n- efe\n- staj"
    with pytest.raises(ToolError, match="no such note: nobody"):
        run(ctx, action="read", name="nobody")


def test_memory_list_and_search(ctx, mem):
    listed = run(ctx, action="list").text.splitlines()
    assert listed[0] == "## genel (/notes/genel) — 2 notes"
    assert "## proje (/notes/proje) — 0 notes" in listed and "(empty)" in listed
    assert run(ctx, action="search", query="efe").text == "- [efe](efe.md) — about efe"
    assert run(ctx, action="search", note="nothing").text.startswith("nothing related in the notes")
    with pytest.raises(ToolError, match="search needs query"):
        run(ctx, action="search")


def test_memory_log_and_dream(ctx, mem):
    assert run(ctx, action="log", note="Finished the test PRs").text == "added to the daily log: /notes/genel/logs/today.md"
    assert mem.book_.logged == ["Finished the test PRs"]
    with pytest.raises(ToolError, match="log needs note"):
        run(ctx, action="log")
    ctx.state.pop("memory_wrote", None)
    assert run(ctx, action="dream").text == "Dream bitti:\n- merged two notes"
    assert ("dream", True) in mem.calls and ctx.state["memory_wrote"] is True


def test_memory_dream_with_no_changes(ctx, mem, monkeypatch):
    monkeypatch.setattr(mem, "dream", lambda force=False, cwd=None: [])
    assert run(ctx, action="dream").text == "Dream bitti:\n- no changes"


def test_memory_restore_lists_restores_and_rejects(ctx, mem):
    assert run(ctx, action="restore").text == "backups (newest first): 20261210-120000, 20261201-090000"
    assert mem.bumped == 0
    r = run(ctx, action="restore", backup="20261210-120000").text
    assert r.startswith("restored backup 20261210-120000 (7 notes)") and mem.bumped == 1
    with pytest.raises(ToolError, match="no backup named 1999"):
        run(ctx, action="restore", backup="1999")


def test_memory_restore_with_no_backups(ctx, mem, monkeypatch):
    monkeypatch.setattr(mem.book_, "backups", lambda: [])
    assert run(ctx, action="restore").text == "backups (newest first): none"


def test_memory_search_and_recent_chats_pass_the_day_range(ctx, mem):
    from alice.memory import _day_start

    assert run(ctx, action="search_chats", query="exam", after="2026-12-01").text == "chats about exam"
    assert mem.calls[-1] == ("search_chats", "exam", _day_start("2026-12-01"), None)
    with pytest.raises(ToolError, match="search_chats needs query"):
        run(ctx, action="search_chats")
    assert run(ctx, action="recent_chats").text == "last 5 chats"
    assert run(ctx, action="recent_chats", n=2, before="2026-12-10").text == "last 2 chats"
    assert mem.calls[-1] == ("recent_chats", 2, None, _day_start("2026-12-10"))


def test_memory_followups(ctx, mem):
    from alice.memory import _parse_day

    assert run(ctx, action="followup", note="ask about the exam", due="2026-12-20").text == "takip eklendi #4"
    assert mem.calls[-1] == ("add_followup", "ask about the exam", _parse_day("2026-12-20"), "ask")
    run(ctx, action="followup", note="finish the PR")  # no day: unfinished work
    assert mem.calls[-1] == ("add_followup", "finish the PR", None, "open")
    with pytest.raises(ToolError, match="followup needs due"):
        run(ctx, action="followup", note="remind me", followup_kind="remind")
    with pytest.raises(ToolError, match="followup needs note"):
        run(ctx, action="followup")
    assert run(ctx, action="followups").text == "#4 ask about the exam (2026-12-20)"


def test_memory_followups_empty(ctx, mem, monkeypatch):
    monkeypatch.setattr(mem, "followups", lambda: [])
    assert run(ctx, action="followups").text == "no open follow-ups"


def test_memory_done(ctx, mem):
    assert run(ctx, action="done", id="4").text == "closed: ask about the exam"
    assert run(ctx, action="done", id=9).text == "#9 not found"
    with pytest.raises(ToolError, match="done needs id"):
        run(ctx, action="done")


def test_memory_unknown_action(ctx, mem):
    with pytest.raises(ToolError, match="unknown action: teleport"):
        run(ctx, action="teleport")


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
