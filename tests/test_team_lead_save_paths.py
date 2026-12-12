"""alice/team.py: the paths a full test run never reaches on its own. A member's agent picks up team messages after
a tool step; the lead puts back messages that arrive as the project stops, and reports a turn that blew up; save()
gives up quietly when the project is deleted while it waits for the lock, or when the state can't be written.
No test here calls a model: the lead's agent is a stand-in and the member's agent is never run."""
from __future__ import annotations

from types import SimpleNamespace

from alice import team as team_mod
from alice.team import LEAD, TEAM_MESSAGE, Message, Team
from tests.test_team import make
from tests.test_team_more import make_team


# ------------------------------------------------------------------ a member's agent
def test_member_agent_adds_new_team_messages_after_a_tool_step(workdir):
    _, _, ctx = make(lambda *a, **k: "x", workdir)
    team = Team(ctx, "hedef")
    m = team.add({"name": "docs", "task": "read the docs"})
    agent = team._make_agent(m)
    before = len(agent.messages)
    agent.on_step()  # nothing waiting: the conversation stays as it is
    assert len(agent.messages) == before
    team.inbox["docs"] = [Message(LEAD, "docs", "use English"), Message("tests", "docs", "done here")]
    agent.on_step()
    assert agent.messages[-1] == {"role": "user", "content": TEAM_MESSAGE + "\n[alice -> docs] use English\n"
                                                             "[tests -> docs] done here"}
    assert team.inbox["docs"] == []  # taken, so the next step doesn't add them again


# ------------------------------------------------------------------ the lead's loop
def _lead(team, run_turn=None):
    team.lead_agent = SimpleNamespace(messages=[{"role": "system", "content": ""}], run_turn=run_turn)


def test_lead_puts_back_messages_that_arrive_as_the_project_stops(workdir):
    """A message that lands while Stop is pressed stays in the inbox for Resume instead of being dropped."""
    team = make_team(workdir)
    _lead(team, run_turn=lambda *a, **k: (_ for _ in ()).throw(AssertionError("no turn after Stop")))
    early = Message(LEAD, LEAD, "already waiting")
    team.inbox[LEAD] = [early]
    late = Message("backend", LEAD, "finished the API")

    def wait_messages(name, timeout, cancelled=lambda: False):
        team.stopped = True  # Stop pressed while the lead waited
        return [late]

    team.wait_messages = wait_messages
    team._lead_loop()
    assert team.inbox[LEAD] == [late, early]  # the new one first, ahead of what was already there
    assert team.lead_state == "idle" and team.lead_thread is None


def test_lead_reports_a_turn_that_fails_and_goes_idle(workdir):
    team = make_team(workdir)

    def run_turn(prompt, max_steps):
        assert "finished the API" in prompt
        raise RuntimeError("provider gone")

    _lead(team, run_turn)
    team.inbox[LEAD] = [Message("backend", LEAD, "finished the API")]
    emitted, saves = [], []
    team._emit = lambda text, kind="info": emitted.append(text)
    real_changed = team._changed
    team._changed = lambda save=False: (saves.append(save), real_changed(save))
    team._lead_loop()
    assert team.lead_last == "lead failed: RuntimeError: provider gone"
    assert team.lead_state == "idle"
    assert emitted == ["lead failed: RuntimeError: provider gone"]
    assert saves[-1] is True  # the failure is saved, so a reopened project shows it
    assert team.path().exists()


# ------------------------------------------------------------------ save()
def test_save_skips_a_project_deleted_while_it_waited_for_the_lock(workdir):
    team = make_team(workdir)

    class DeletedMeanwhile:
        def __enter__(self):
            team.deleted = True  # another thread deleted the project while this one waited
            return self

        def __exit__(self, *exc):
            return False

    team._save_lock = DeletedMeanwhile()
    team.save()
    assert not team.path().exists()
    assert not team.path().with_suffix(".json.tmp").exists()


def test_save_gives_up_quietly_when_the_state_cannot_be_written(workdir, caplog):
    team = make_team(workdir)
    team._body = lambda: {"bad": object()}  # json can't write it: TypeError
    with caplog.at_level("DEBUG", logger=team_mod.log.name):
        team.save()  # does not raise: an agent's save must not stop its work
    assert not team.path().exists()
    assert any(team.id in r.getMessage() for r in caplog.records)
