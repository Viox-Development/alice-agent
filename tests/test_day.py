"""One view of the day (alice/day.py) behind the card, the welcome, the brief and KAIROS, and KAIROS's proposals."""

from __future__ import annotations

import time
from datetime import datetime

import pytest

from alice import day, kairos, presence, session, work
from alice.extras import brief
from alice.tools.base import ToolContext, ToolError
from tests.conftest import make_config

NOW = datetime(2026, 12, 16, 9, 0).timestamp()


def row(tid, phase, updated=NOW - 3600, **k):
    return {"id": tid, "title": tid, "phase": phase, "updated": updated, **k}


def test_what_waits_for_the_user_comes_first_and_running_work_never():
    rows = [row("stopped", "stopped", outcome="error"), row("run", "working"), row("done", "finished", done_note="PR merged"),
            row("late", "waiting", waiting_on="Ayşe", due="2026-12-15"), row("ask", "needs_answer"),
            row("old", "finished", updated=NOW - 40 * 86400), row("closed", "done", due="2026-12-01"),
            row("later", "waiting", due="2027-01-01"), row("odd", "waiting", due="soon")]
    assert [t["id"] for t in day.priorities(rows, NOW)] == ["ask", "late", "done"]
    facts = day.for_model(day.priorities(rows, NOW))
    assert facts[1]["state"] == "waits for Ayşe, due 2026-12-15" and facts[0]["users_step"] == "answer its question"
    assert facts[2]["alice_did"] == "PR merged"
    assert day.priorities([], NOW) == []


@pytest.fixture
def late_task():
    session.set_meta("t1", title="Send the form", task={"parent": "p", "started": NOW, "outcome": "done", "due": "2026-12-15",
                                                       "waiting_on": "Ayşe"})


def test_the_brief_and_the_welcome_name_it(late_task):
    g = brief.gather({}, now=datetime.fromtimestamp(NOW), weather_fn=lambda c: "")
    assert g["priorities"][0].startswith("Send the form") and "Send the form" in brief.render(g)
    b = {"greeting": "Hi", "away": "2 h", "events": [], "mail": [], "focus": presence.waiting_tasks(datetime.fromtimestamp(NOW))}
    assert presence.has_news(b) and "Send the form" in presence.compose(b)


def test_kairos_sees_focus_and_wakes_once_for_a_due_task(late_task, tmp_path):
    k = kairos.Kairos(make_config({"brain": ["a:m"]}), idle=lambda: None, path=tmp_path / "k.json", prwatch=lambda: [])
    sig, = k.signals(NOW, {})
    assert "Send the form" in sig.text and k.signals(NOW, {"seen": {sig.key: NOW}}) == []
    assert "Send the form: waits for Ayşe" in k.context(NOW, {})


def test_kairos_leaves_one_proposal_and_respects_a_no(tmp_path):
    def ctx():
        return ToolContext(cwd=tmp_path, config=make_config({"brain": ["a:m"]}))

    tool, c = kairos.KairosSuggest(), ctx()
    tool.run(c, "Answer the bank", "draft it", "mail-1")
    with pytest.raises(ToolError, match="already made"):
        tool.run(c, "Another", "x", "mail-2")
    work.dismiss_suggestion(work.list_suggestions()[0]["id"])
    with pytest.raises(ToolError, match="set this aside"):
        tool.run(ctx(), "Bank again", "x", "mail-1")
    for i in range(kairos.MAX_PROPOSALS):
        work.add_suggestion(f"p{i}", "x")
    with pytest.raises(ToolError, match="Enough"):
        tool.run(ctx(), "One more", "x", "mail-3")


def test_the_tool_of_the_day_uses_the_users_own_work_once_a_month():
    rows = [row("form", "waiting", waiting_on="Ayşe"), row("site", "stopped", reason="Stopped by hand")]
    first = work.tool_from_work(rows)
    assert first["key"] == "own_watch" and "form" in first["send"]
    work.add_card("m", 0, "tool", first)
    assert work.tool_from_work(rows)["key"] == "own_continue"
    assert work.next_tool()[0] == 0  # the fixed list doesn't lose its place
    work.add_card("m", 0, "tool", work.tool_from_work(rows))
    assert work.tool_from_work(rows) is None
    assert work.tool_from_work(rows, time.time() + 31 * 86400)["key"] == "own_watch"
