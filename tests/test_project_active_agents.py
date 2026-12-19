"""A project's agent count shows who is at work now; ended and replaced agents fold away with why they ended (#1223).

The example in the issue: six agents ever made, of which three run, one waits in the queue and two were replaced by a
model switch. The screens showed "6 agents", which read as six models running at once."""

from __future__ import annotations

import json
import threading

import pytest

from alice.app.server import STATIC
from alice.team import list_projects
from alice.team_tools import LeadAssign
from alice.tools.base import ToolError
from tests.test_side_pane import _run_pure, node
from tests.test_team import Team, make

ISSUE = [
    {"name": "workspace", "status": "running", "model": "auto", "picked": "kod · claude-opus-4-5"},
    {"name": "cloudapp", "status": "stopped", "model": "claude:claude-sonnet-4-5", "replaced_by": "cloudapp2"},
    {"name": "sync", "status": "running", "model": "fast"},
    {"name": "passkey", "status": "done", "model": "auto", "replaced_by": "passkey2"},
    {"name": "cloudapp2", "status": "asking", "model": "openrouter:anthropic/claude-opus-4-5", "replaces": "cloudapp"},
    {"name": "passkey2", "status": "queued", "model": "auto", "replaces": "passkey"},
]


def _wait_script(gate: threading.Event):
    """Agents that keep working until the gate opens, so a replacement meets a running agent."""

    def run(model, messages, tools, **kw):
        gate.wait(10)
        return "rapor"

    return run


# ---------------------------------------------------------------- the team model


def test_a_replacement_stops_the_old_agent_and_takes_over_its_place(workdir):
    gate = threading.Event()
    agent, _, ctx = make(_wait_script(gate), workdir)
    team = Team(ctx, "hedef", review=False)
    old = team.add({"name": "cloudapp", "task": "bulut uygulaması"})
    after = team.add({"name": "docs", "task": "belgeler", "after": ["cloudapp"]})
    team._launch(old)
    assert team.wait_until(lambda: old.agent is not None, 10)

    new = team.add_member({"name": "cloudapp2", "task": "bulut uygulaması, başka modelle", "replaces": "cloudapp"})
    gate.set()
    assert team.wait_until(lambda: old.status not in ("running", "waiting", "asking"), 10)
    assert old.status == "stopped" and old.replaced_by == "cloudapp2" and new.replaces == "cloudapp"
    assert after.after == ["cloudapp2"]  # those waiting for the old agent wait for the one that took over
    assert any(t["kind"] == "replace" and t["text"] == "cloudapp → cloudapp2" for t in team.timeline)
    assert any("takes over cloudapp's job" in x.text for x in team.log)
    snap = {m["name"]: m for m in team.snapshot()["members"]}
    assert snap["cloudapp"]["replaced_by"] == "cloudapp2" and snap["cloudapp2"]["replaces"] == "cloudapp"


def test_a_queued_or_reviewed_agent_is_replaced_without_running(workdir):
    agent, _, ctx = make(lambda *a, **k: "rapor", workdir)
    team = Team(ctx, "hedef")
    q = team.add({"name": "passkey", "task": "passkey"})
    team.add({"name": "passkey2", "task": "passkey yeniden", "replaces": "passkey"})
    assert q.status == "stopped" and q.replaced_by == "passkey2" and q.ended and q.agent is None


def test_replaces_is_checked(workdir):
    agent, _, ctx = make(lambda *a, **k: "x", workdir)
    team = Team(ctx, "hedef")
    with pytest.raises(ToolError, match="unknown agent in replaces"):
        team.add({"name": "b", "task": "x", "replaces": "kimse"})
    assert "b" not in team.members
    team.add({"name": "a", "task": "x"})
    team.add({"name": "a2", "task": "x", "replaces": "a"})
    with pytest.raises(ToolError, match="already replaced by a2"):
        team.add({"name": "a3", "task": "x", "replaces": "a"})


def test_a_replaced_agent_is_saved_listed_and_not_resumed(workdir):
    agent, _, ctx = make(lambda *a, **k: "rapor", workdir)
    team = Team(ctx, "Kaydedilen hedef", review=False)
    team.add({"name": "cloudapp", "task": "a", "model": "a:m"})
    team.add({"name": "cloudapp2", "task": "a", "replaces": "cloudapp"})
    team.save()
    row = next(r for r in list_projects() if r["id"] == team.id)
    assert row["members"] == [
        {"name": "cloudapp", "status": "stopped", "model": "a:m", "picked": "", "replaces": "", "replaced_by": "cloudapp2"},
        {"name": "cloudapp2", "status": "queued", "model": "auto", "picked": "", "replaces": "cloudapp", "replaced_by": ""},
    ]

    loaded = Team.load(team.id, ctx)
    old, new = loaded.members["cloudapp"], loaded.members["cloudapp2"]
    assert old.replaced_by == "cloudapp2" and new.replaces == "cloudapp"
    loaded.resume()  # the project goes on: the successor runs, the replaced agent stays ended
    assert loaded.wait_until(lambda: new.status == "done", 10)
    assert old.status == "stopped" and old.agent is None


def test_the_lead_replaces_an_agent_with_assign(workdir):
    agent, _, ctx = make(lambda *a, **k: "rapor", workdir)
    team = Team(ctx, "hedef", review=False)
    team.add({"name": "sync", "task": "eşitleme"})
    tool = LeadAssign(team)
    assert "replaces" in tool.parameters["properties"]
    out = tool.run(ctx, name="sync2", task="eşitleme, güçlü modelle", replaces="sync").text
    assert "sync stopped, its job is sync2's now" in out
    assert team.members["sync"].replaced_by == "sync2"
    assert "(replaces sync)" in tool.summary({"name": "sync2", "task": "x", "replaces": "sync"})


# ---------------------------------------------------------------- the rules both screens share


@node
def test_the_count_shows_who_is_at_work_now():
    out = _run_pure(f"""
      const m = {json.dumps(ISSUE)};
      const done = [{{name: "a", status: "done"}}, {{name: "b", status: "done"}}, {{name: "c", status: "failed"}},
                    {{name: "d", status: "stopped", replaced_by: "e"}}];
      return {{
        counts: wvTeamCounts(m), line: wvTeamLine(m),
        review: wvTeamLine([{{name: "a", status: "review"}}, {{name: "b", status: "waiting"}}]),
        over: wvTeamLine(done), none: wvTeamLine([]), missing: wvTeamLine(undefined),
        crashed: wvTeamLine([{{name: "a", status: "failed"}}, {{name: "b", status: "failed"}}]),
        mixed: wvTeamLine([{{name: "a", status: "failed"}}, {{name: "b", status: "done"}}, {{name: "c", status: "stopped"}},
                           {{name: "d", status: "failed", replaced_by: "e"}}, {{name: "e", status: "done"}}]),
        failedCounts: wvTeamCounts([{{name: "a", status: "failed"}}, {{name: "b", status: "stopped"}}]),
      }};
    """)
    assert out["counts"] == {"working": 3, "queued": 1, "review": 0, "ended": 2, "done": 1, "failed": 0, "stopped": 0,
                             "total": 6}
    assert out["line"] == "3 working · 1 queued"
    assert out["review"] == "1 working · 1 awaiting review"
    # with nobody at work it says how they ended; a replaced agent's job went on in its successor, so it is not counted
    assert out["over"] == "2 done · 1 failed"
    # a failed agent is not one the user stopped (#1283); a replaced one is counted in neither
    assert out["crashed"] == "2 failed"
    assert out["mixed"] == "2 done · 1 failed · 1 stopped"
    assert out["failedCounts"]["failed"] == 1 and out["failedCounts"]["stopped"] == 1
    assert out["none"] == out["missing"] == ""


@node
def test_ended_agents_are_grouped_with_why_they_ended_and_each_shows_its_model():
    out = _run_pure(f"""
      const m = {json.dumps(ISSUE)};
      const g = wvTeamGroups(m);
      const st = (s) => ({{running: "doing", done: "done", stopped: "error"}}[s] || "");
      return {{
        live: g.live.map((x) => x.name), ended: g.ended.map((x) => x.name),
        why: m.map(wvAgentEnd), models: m.map(wvAgentModel),
        plain: [wvAgentEnd({{status: "done"}}), wvAgentEnd({{status: "failed"}}), wvAgentEnd({{status: "stopped"}})],
        steps: wvTeamSteps(m, st),
      }};
    """)
    assert out["live"] == ["workspace", "sync", "cloudapp2", "passkey2"]
    assert out["ended"] == ["cloudapp", "passkey"]
    assert out["why"] == ["", "replaced by cloudapp2", "", "replaced by passkey2", "", ""]
    assert out["models"] == ["claude-opus-4-5", "claude-sonnet-4-5", "fast", "", "claude-opus-4-5", ""]
    assert out["plain"] == ["Done", "Failed", "Stopped"]
    assert [s["text"] for s in out["steps"]] == [
        "workspace · claude-opus-4-5", "sync · fast", "cloudapp2 · claude-opus-4-5", "passkey2",
        "cloudapp · claude-sonnet-4-5 · replaced by cloudapp2", "passkey · replaced by passkey2",
    ]
    assert out["steps"][0]["state"] == "doing" and out["steps"][4]["state"] == "error"


def test_every_screen_counts_with_the_shared_rule():
    """Desktop list, project page, task pages and the phone all use the shared count, not the number of agents ever made."""
    for name, uses in {
        "projects.js": ("wvTeamLine(p.members)", 'section("ended"', "wvAgentModel(m)", "wvAgentEnd(m)"),
        "ui.js": ("wvTeamLine(p.members)",),
        "duet.js": ("wvTeamLine(p.members)", "wvTeamGroups(p.members)"),
        "side.js": ("wvTeamLine(p.members)", "wvTeamSteps(p.members"),
        "dm.js": ("wvTeamLine(p.members)",),
        "dm-work.js": ("wvTeamLine(pr.members)", "wvTeamSteps(pr.members"),
        "m.js": ("wvTeamLine(mem)", "wvTeamGroups(d.members)", "Ended ({n})"),
    }.items():
        src = (STATIC / name).read_text(encoding="utf-8")
        for part in uses:
            assert part in src, (name, part)
        assert '_("{n} agents", { n: (p.members' not in src and '_("{n} agents", { n })' not in src, name
    # the ended group starts folded
    assert 'section("ended", _("Ended"), wvTeamGroups(d.members).ended.map((m) => threadItem(m)), "", true)' in \
        (STATIC / "projects.js").read_text(encoding="utf-8")
