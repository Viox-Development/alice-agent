"""The project tools' less travelled paths (alice/team_tools.py): missing pages and screenshots, site study limits and
unwritable research folders, the folder summary, plan council notes, plan and agent definition errors, and the lead's
ask/finish/status tools."""

from __future__ import annotations

import base64
import pathlib
import types

import pytest

import alice.council as council_mod
import alice.design_check as dc
import alice.site as site
from alice import team_tools as tt
from alice.team import COUNCIL, LEAD, MAX_MEMBERS, RESEARCH_DIR
from alice.tools.base import ToolContext, ToolError
from tests.conftest import make_config
from tests.test_team_more import make_team

PNG = base64.b64encode(b"png-bytes").decode()


def fake_team(cwd, **extra):
    """Just enough of a Team for the agent tools: they read cwd, goal and members and call mark."""
    marks: list[tuple] = []
    team = types.SimpleNamespace(
        cwd=cwd,
        goal="A landing page",
        members={},
        marks=marks,
        mark=lambda *a: marks.append(a),
        design_brief=lambda m: "",
    )
    for k, v in extra.items():
        setattr(team, k, v)
    return team


def ctx_for(cwd):
    return ToolContext(cwd=cwd, config=make_config({"brain": ["a:m"]}))


# ------------------------------------------------------------------ design_check
def test_design_check_without_an_entry_page_asks_for_the_page_first(tmp_path, monkeypatch):
    monkeypatch.setattr(site, "find_entry", lambda root: "")
    res = tt.DesignCheck(fake_team(tmp_path), "web").run(ctx_for(tmp_path))
    assert res.is_error and "index.html" in res.text


def test_design_check_without_screenshots_only_counts_patterns(tmp_path, monkeypatch):
    monkeypatch.setattr(site, "find_entry", lambda root: "index.html")
    monkeypatch.setattr(site, "screenshots", lambda base, entry: {})
    monkeypatch.setattr(dc, "lint", lambda base: [])
    monkeypatch.setattr(dc, "report", lambda found: "")
    monkeypatch.setattr(dc, "critique", lambda *a, **k: pytest.fail("no critique without screenshots"))
    tool = tt.DesignCheck(fake_team(tmp_path), "web")
    res = tool.run(ctx_for(tmp_path))
    assert not res.is_error
    assert "Pattern check: clean." in res.text and "Couldn't take a screenshot" in res.text
    assert tool.critiques == 0


def test_design_check_falls_back_to_the_project_folder_for_the_entry(tmp_path, monkeypatch):
    agent_dir, project = tmp_path / "wt", tmp_path / "project"
    agent_dir.mkdir()
    project.mkdir()
    seen: dict = {}
    monkeypatch.setattr(site, "find_entry", lambda root: "index.html" if root == project else "")
    monkeypatch.setattr(site, "screenshots", lambda base, entry: seen.setdefault("base", base) and {})
    monkeypatch.setattr(dc, "lint", lambda base: [])
    monkeypatch.setattr(dc, "report", lambda found: "")
    tt.DesignCheck(fake_team(project), "web").run(ctx_for(agent_dir))
    assert seen["base"] == project


# ------------------------------------------------------------------ site_study
def study_tool(tmp_path, monkeypatch, shots=None, text="Layout: big hero\nmore", reachable=(True, "https://saab.com/")):
    monkeypatch.setattr(site, "reachable", lambda url: reachable)
    monkeypatch.setattr(site, "capture", lambda *a, **k: dict(shots) if shots is not None else {"masaüstü": PNG})
    monkeypatch.setattr(dc, "study", lambda *a, **k: text)
    team = fake_team(tmp_path)
    return tt.SiteStudy(team, "web"), team


def test_site_study_summary_is_the_address(tmp_path, monkeypatch):
    tool, _team = study_tool(tmp_path, monkeypatch)
    assert tool.summary({"url": "https://saab.com/" + "x" * 200}) == ("https://saab.com/" + "x" * 200)[:120]
    assert tool.summary({}) == ""


@pytest.mark.parametrize("url", ["localhost:3000", "http://10.0.0.5", "192.168.1.2", "http://169.254.1.1", "https://"])
def test_site_study_refuses_local_and_empty_addresses(tmp_path, monkeypatch, url):
    tool, _team = study_tool(tmp_path, monkeypatch, reachable=None)
    res = tool.run(ctx_for(tmp_path), url=url)
    assert res.is_error and "real sites" in res.text


def test_site_study_stops_after_the_per_agent_limit(tmp_path, monkeypatch):
    tool, _team = study_tool(tmp_path, monkeypatch)
    tool.studies = tool.MAX_STUDIES
    res = tool.run(ctx_for(tmp_path), url="saab.com")
    assert res.is_error and f"{tool.MAX_STUDIES} sites were studied" in res.text


def test_site_study_without_screenshots_does_not_count_and_says_not_to_guess(tmp_path, monkeypatch):
    tool, _team = study_tool(tmp_path, monkeypatch, shots={})
    res = tool.run(ctx_for(tmp_path), url="saab.com")
    assert res.is_error and "don't guess" in res.text
    assert tool.studies == 0


def test_site_study_with_an_unwritable_research_folder_still_returns_the_study(tmp_path, monkeypatch):
    (tmp_path / RESEARCH_DIR).write_text("a file where the folder should be")
    tool, team = study_tool(tmp_path, monkeypatch, shots={"masaüstü": PNG, "telefon": PNG})
    res = tool.run(ctx_for(tmp_path), url="https://www.saab.com/aero")
    assert not res.is_error and "Layout: big hero" in res.text
    assert f"{RESEARCH_DIR}/saab-com-*.png" in res.text and res.images == [PNG, PNG]
    assert team.marks == [("web", "design", "site_study www.saab.com: Layout: big hero")]
    assert tool.studies == 1


def test_site_study_when_the_vision_model_fails_attaches_the_images_and_marks_nothing(tmp_path, monkeypatch):
    tool, team = study_tool(tmp_path, monkeypatch, text="")
    res = tool.run(ctx_for(tmp_path), url="saab.com")
    assert not res.is_error and "couldn't analyse it" in res.text
    assert res.images == [PNG] and team.marks == []
    assert (tmp_path / RESEARCH_DIR / "saab-com-masaustu.png").read_bytes() == b"png-bytes"
    assert not (tmp_path / RESEARCH_DIR / "saab-com.md").exists()


# ------------------------------------------------------------------ team_wait
def test_team_wait_that_times_out_says_so_and_restores_the_status(tmp_path):
    member = types.SimpleNamespace(status="running", question="")
    calls: list = []
    team = fake_team(
        tmp_path,
        members={"web": member},
        _changed=lambda: calls.append(member.status),
        wait_messages=lambda me, secs, cancelled: calls.append(secs) or [],
    )
    res = tt.TeamWait(team, "web").run(ctx_for(tmp_path), seconds=5000)
    assert "time ran out" in res.text
    assert calls == ["waiting", 600, "running"] and member.status == "running"


# ------------------------------------------------------------------ _tree
def test_tree_lists_folders_with_a_few_children_and_skips_hidden_and_heavy_ones(tmp_path):
    (tmp_path / ".git").mkdir()
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "empty").mkdir()
    big = tmp_path / "big"
    big.mkdir()
    for i in range(60):
        (big / f"f{i:02}.txt").write_text("x")
    (big / ".hidden").write_text("x")
    (tmp_path / "README.md").write_text("x")
    rows = tt._tree(tmp_path).splitlines()
    assert rows[0].startswith("big/  (") and rows[0].count(",") == 11 and ".hidden" not in rows[0]
    assert rows[1:] == ["empty/  (empty)", "README.md"]


def test_tree_marks_an_unreadable_folder_and_stops_at_the_limit(tmp_path, monkeypatch):
    for name in ("a", "b", "c"):
        (tmp_path / name).mkdir()
    real = pathlib.Path.iterdir

    def iterdir(self):
        if self.name == "a":
            raise PermissionError("no")
        return real(self)

    monkeypatch.setattr(pathlib.Path, "iterdir", iterdir)
    assert tt._tree(tmp_path, limit=2).splitlines() == ["a/  ((unreadable))", "b/  (empty)", "…"]


def test_tree_of_an_unreadable_or_empty_root(tmp_path):
    assert tt._tree(tmp_path / "missing") == "(empty folder)"
    assert tt._tree(tmp_path) == "(empty folder)"


# ------------------------------------------------------------------ route_plan_notes
def test_route_plan_notes_skips_refuted_findings_and_keeps_unowned_ones_general():
    specs = [{"name": "Web"}]
    snap = {
        "findings": [
            {"title": "Refuted idea", "status": "refuted", "agent": "web"},
            {"title": "Add a 404 page", "fix": "serve 404.html", "agent": "WEB "},
            {"title": "Pick one font family", "agent": "ghost"},
            {"title": "Keep the CSS small"},
        ],
        "result": {"conditions": ["Test on a phone"]},
    }
    general = tt.route_plan_notes(snap, specs)
    assert specs[0]["constraints"] == "Kurul notu: Add a 404 page → serve 404.html"
    assert general == ["Pick one font family", "Keep the CSS small", "Test on a phone"]


# ------------------------------------------------------------------ plan
def lead_team(workdir, monkeypatch, council=True):
    team = make_team(workdir)
    team.council = council
    added: list[dict] = []
    monkeypatch.setattr(
        team, "add_member", lambda spec, announce=True: added.append(spec) or types.SimpleNamespace(name=spec["name"])
    )
    return team, added


def test_plan_summary_lists_the_agent_names(workdir, monkeypatch):
    team, _added = lead_team(workdir, monkeypatch)
    tool = tt.LeadPlan(team)
    assert tool.summary({"agents": [{"name": "web"}, "junk", {"name": "tests"}]}) == "plan: web, tests"
    assert tool.summary({}) == "plan: "


@pytest.mark.parametrize(
    "agents, match",
    [
        ([], "en az bir ajan"),
        (["not a dict"], "en az bir ajan"),
        ([{"name": f"a{i}", "task": "t"} for i in range(MAX_MEMBERS + 1)], f"at most {MAX_MEMBERS} agents"),
        ([{"name": "Bad Name!", "task": "t"}], "invalid or repeated agent name: bad name!"),
        ([{"name": LEAD, "task": "t"}], f"invalid or repeated agent name: {LEAD}"),
        ([{"name": "web", "task": "t"}, {"name": "WEB", "task": "t"}], "invalid or repeated agent name: a repeat"),
    ],
)
def test_plan_refuses_bad_agent_lists_before_the_council(workdir, monkeypatch, agents, match):
    team, added = lead_team(workdir, monkeypatch)
    monkeypatch.setattr(team, "_council", lambda *a, **k: pytest.fail("no council for a broken plan"))
    with pytest.raises(ToolError, match=match):
        tt.LeadPlan(team).run(team.parent_ctx, summary="s", agents=agents)
    assert added == []


@pytest.mark.parametrize(
    "spec, match",
    [
        ({"task": "  "}, "web: task is empty"),
        ({"isolation": "vm"}, "web: isolation must be shared, worktree, readonly"),
        ({"thinking": "max"}, "web: thinking must be off, low"),
        ({"after": ["ghost"]}, "web: unknown agent in after: ghost"),
    ],
)
def test_plan_checks_each_agent_definition(workdir, monkeypatch, spec, match):
    team, added = lead_team(workdir, monkeypatch)
    with pytest.raises(ToolError, match=match):
        tt.LeadPlan(team).run(team.parent_ctx, summary="s", agents=[{"name": "web", "task": "build it", **spec}])
    assert added == []


def test_plan_needs_after_agents_earlier_in_the_list(workdir, monkeypatch):
    team, _added = lead_team(workdir, monkeypatch)
    agents = [{"name": "tests", "task": "test it", "after": ["web"]}, {"name": "web", "task": "build it"}]
    with pytest.raises(ToolError, match="tests: the agents in after must come before it"):
        tt.LeadPlan(team).run(team.parent_ctx, summary="s", agents=agents)


def test_plan_starts_without_the_council_when_it_could_not_meet(workdir, monkeypatch):
    team, added = lead_team(workdir, monkeypatch)
    snap = {"state": "failed", "findings": [{"title": "Unowned note"}]}
    monkeypatch.setattr(team, "_council", lambda *a, **k: snap)
    monkeypatch.setattr(council_mod, "report", lambda s: "REPORT")
    res = tt.LeadPlan(team).run(team.parent_ctx, summary="s", agents=[{"name": "web", "task": "build it"}])
    assert not res.is_error and [a["name"] for a in added] == ["web"]
    assert "Plan approved, the agents started: web" in res.text and "REPORT" in res.text
    notes = res.text.split("General notes")[1]
    assert notes.index("The plan council couldn't meet") < notes.index("Unowned note")
    assert team.plan_rejects == 0 and team.council_busy == 0


# ------------------------------------------------------------------ ask_user, finish, project_status
def test_ask_user_refuses_an_empty_question_and_passes_a_real_one(tmp_path):
    asked: list[str] = []
    tool = tt.LeadAskUser(fake_team(tmp_path, ask_user=asked.append))
    with pytest.raises(ToolError, match="empty"):
        tool.run(ctx_for(tmp_path), question="  ")
    assert "passed to the user" in tool.run(ctx_for(tmp_path), question="Mavi mi yeşil mi?").text
    assert asked == ["Mavi mi yeşil mi?"]


def test_finish_waits_for_a_meeting_council(tmp_path):
    team = fake_team(tmp_path, council_busy=1, finish=lambda s: pytest.fail("not finished while the council meets"))
    res = tt.LeadFinish(team).run(ctx_for(tmp_path), summary="done")
    assert res.is_error and "still meeting" in res.text


def test_finish_lists_the_agents_still_open(tmp_path):
    members = {
        n: types.SimpleNamespace(name=n, status=s)
        for n, s in [("web", "running"), ("tests", "review"), ("docs", "queued"), ("old", "done")]
    }
    team = fake_team(tmp_path, council_busy=0, members=members, finish=lambda s: pytest.fail("not finished"))
    res = tt.LeadFinish(team).run(ctx_for(tmp_path), summary="done")
    assert res.is_error and "web, tests, docs" in res.text and "old" not in res.text


def test_finish_with_an_empty_summary_and_project_status(tmp_path):
    done: list[str] = []
    team = fake_team(tmp_path, council_busy=0, finish=done.append, status_text=lambda: "web: done")
    assert "project finished" in tt.LeadFinish(team).run(ctx_for(tmp_path), summary=None).text
    assert done == [""]
    assert tt.LeadStatus(team).run(ctx_for(tmp_path)).text == "web: done"


def test_the_council_name_is_never_an_agent_name(workdir, monkeypatch):
    team, _added = lead_team(workdir, monkeypatch)
    with pytest.raises(ToolError, match=COUNCIL):
        tt.LeadPlan(team).run(team.parent_ctx, summary="s", agents=[{"name": COUNCIL, "task": "t"}])
