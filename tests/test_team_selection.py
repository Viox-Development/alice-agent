"""When the chat may start an agent team (#1395): small and ordinary medium jobs are done directly or by one task; a
team needs separable parallel parts, or the user asking for one. No real Team runs: it is faked."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from alice.config import Config, default_config_dict
from alice.tools.base import ToolContext, ToolError
from alice.tools.groups import select_groups
from alice.tools.tasks import TeamTool


class FakeTeam:
    made: list[FakeTeam] = []

    def __init__(self, ctx, goal, max_parallel, publish, review, council, pr=False):
        self.id, self.goal, self.specs = f"p{len(FakeTeam.made) + 1}", goal, []
        FakeTeam.made.append(self)

    def add(self, spec):
        self.specs.append(spec)

    def start(self, plan):
        pass

    def status_text(self):
        return "ok"


@pytest.fixture
def chat(monkeypatch, tmp_path):
    """A ToolContext inside a chat whose latest user message is set by the test."""
    from alice import team

    FakeTeam.made = []
    monkeypatch.setattr(team, "Team", FakeTeam)
    ctx = ToolContext(cwd=tmp_path, config=Config(default_config_dict()))

    def said(text: str) -> ToolContext:
        msgs = [{"role": "system", "content": "sys"}, {"role": "user", "content": text}]
        ctx.state["agent"] = SimpleNamespace(messages=msgs)
        return ctx

    return said


SMALL = "README'deki yazım hatasını düzelt"
MEDIUM = "parser.py'deki tarih ayrıştırma hatasını bul, düzelt ve testini yaz"


def test_small_job_does_not_start_a_team(chat):
    ctx = chat(SMALL)
    with pytest.raises(ToolError, match="not for this job"):
        TeamTool().run(ctx, action="start", goal="fix the typo in README")
    assert FakeTeam.made == [] and "team" not in ctx.state


def test_medium_job_with_one_agent_is_sent_to_task(chat):
    ctx = chat(MEDIUM)
    with pytest.raises(ToolError, match="`task`"):
        TeamTool().run(ctx, action="start", goal="fix the date parser",
                       agents=[{"name": "fixer", "task": "fix and test the parser"}])
    with pytest.raises(ToolError):
        TeamTool().run(ctx, action="start", goal="fix the date parser", parts=["fix the parser", "  "])
    assert FakeTeam.made == []


def test_large_job_with_separable_parts_starts(chat):
    ctx = chat("ödeme sayfasını baştan yap: arayüz, API ve testler")
    out = TeamTool().run(ctx, action="start", goal="rebuild the payment page",
                         parts=["frontend form", "backend API", "end-to-end tests"]).text
    assert "project started" in out and len(FakeTeam.made) == 1


def test_large_job_with_planned_agents_starts(chat):
    ctx = chat("ödeme sayfasını baştan yap")
    TeamTool().run(ctx, action="start", goal="rebuild the payment page",
                   agents=[{"name": "ui", "task": "form"}, {"name": "api", "task": "endpoint"}])
    assert [s["name"] for s in FakeTeam.made[0].specs] == ["ui", "api"]


@pytest.mark.parametrize("asked", ["bunu bir ekip kursun, paralel çalışsınlar", "ajan takımı başlat ve hallet",
                                   "use a team of agents for this", "bu kodu bir takım halinde yap",
                                   "start an agent team"])
def test_user_asking_for_a_team_always_gets_one(chat, asked):
    ctx = chat(asked)
    TeamTool().run(ctx, action="start", goal="whatever the user asked")
    assert len(FakeTeam.made) == 1


def test_a_tool_note_naming_the_team_group_is_not_the_user_asking(chat):
    ctx = chat(SMALL + "\n\n[Tool note: these tools are available for this task: team (agent team project). "
                       "You can load the ones you need with load_tools.]")
    with pytest.raises(ToolError):
        TeamTool().run(ctx, action="start", goal="fix the typo")


def test_outside_a_chat_the_caller_decides(chat):
    # No chat around the call (the app's own project start, other callers): nothing to judge the size by.
    ctx = chat("")
    ctx.state.pop("agent")
    TeamTool().run(ctx, action="start", goal="g")
    assert len(FakeTeam.made) == 1


@pytest.mark.parametrize("text", ["ekibime toplantı notunu mail at", "takımın maçı ne zaman",
                                  "büyük iş çıktı, yarın konuşalım", "email my team the notes"])
def test_everyday_team_words_do_not_open_the_team_tool(text):
    assert "team" not in select_groups(text)


@pytest.mark.parametrize("text", ["bir ajan ekibi kur", "bu kodu bir takım halinde paralel yap", "start an agent team",
                                  "multi-agent ile yap"])
def test_asking_for_an_agent_team_opens_it(text):
    assert "team" in select_groups(text)
