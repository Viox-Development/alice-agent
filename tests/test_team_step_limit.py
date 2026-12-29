"""An agent that ran out of steps is not told to the lead as simply finished."""
from __future__ import annotations

import pytest

from alice.team import MemberUI
from tests.test_team import Team, make, simple


@pytest.mark.parametrize("review", [False, True])
def test_the_lead_hears_that_the_work_may_be_half_done(workdir, monkeypatch, review):
    _, _, ctx = make(simple, workdir)
    team = Team(ctx, "iş", review=review)
    m = team.add({"name": "docs", "task": "yaz", "isolation": "shared"})

    class Cut:
        ctx, messages = None, []
        cancel = type("C", (), {"is_set": staticmethod(lambda: False)})()

        def run_turn(self, _prompt, max_steps=None):
            MemberUI(team, m).info("Adım sınırına ulaşıldı")
            return "yarısı yazıldı"

    m.agent = Cut()
    events: list[str] = []
    monkeypatch.setattr(team, "event", events.append)
    monkeypatch.setattr(team, "_as_careful", lambda _ctx: None)
    team._run_member(m, resume=False)
    assert "half done" in events[0]
