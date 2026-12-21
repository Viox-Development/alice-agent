"""Task lifecycle state machine and resumable checkpoints (#1382): a progress reply or a pause for confirmation never
ends a task as finished, and resuming after the confirmation continues at the pending step."""

from __future__ import annotations

import time
from types import SimpleNamespace

import pytest

from alice.modes import state_machine as lc
from alice.modes.state_machine import Checkpoint, IllegalTransition, Lifecycle, TaskLifecycleState as S
from alice.reflex import agent as agent_mod
from alice.reflex.agent import ScreenAgent
from alice.reflex.loop import ReflexResult
from alice.tools import meta

GOAL = "Önce arama kutusuna tıkla, sonra kedi yaz ve ardından Gönder düğmesine bas"
PARTS = ["arama kutusuna tıkla", "kedi yaz", "Gönder düğmesine bas"]


# ----------------------------------------------------------------------------------------------- the state machine
def test_a_progress_step_never_moves_the_task_and_the_happy_path_reaches_verified():
    t = Lifecycle()
    for s in (S.PLANNING, S.ACTING, S.VERIFYING, S.ACTING):
        t.to(s)
        assert t.progress() is s and t.phase == "in_progress" and not t.terminal
    t.to(S.AWAITING_CONFIRMATION)
    assert t.phase == "awaiting_input" and not t.terminal
    t.to(S.ACTING)
    t.to(S.VERIFYING)
    t.to(S.COMPLETED_VERIFIED)
    assert t.terminal and t.phase == "finished"
    assert [h[1] for h in t.history][0] == "queued"


@pytest.mark.parametrize("pause", sorted(lc.PAUSED))
def test_a_pause_is_never_shown_as_finished(pause):
    assert lc.session_phase(pause) in ("awaiting_input", "paused")
    assert pause not in lc.TERMINAL


def test_illegal_moves_are_refused():
    t = Lifecycle()
    with pytest.raises(IllegalTransition):
        t.to(S.COMPLETED_VERIFIED)  # nothing planned or done yet
    t.to(S.FAILED)
    for s in S:
        assert not t.can(s)
    with pytest.raises(IllegalTransition):
        t.to(S.ACTING)


def test_every_state_but_the_terminal_ones_can_be_stopped_by_the_kill_switch():
    for s in S:
        assert (S.STOPPED_KILLSWITCH in lc.TRANSITIONS[s]) == (s not in lc.TERMINAL)
    assert lc.session_phase(S.STOPPED_KILLSWITCH) == "stopped" and lc.session_phase(S.FAILED) == "failed"


@pytest.mark.parametrize("status,state", [("done", S.COMPLETED_VERIFIED), ("steps_done", S.COMPLETED_UNVERIFIED),
                                          ("needs_confirmation", S.AWAITING_CONFIRMATION),
                                          ("needs_login", S.PAUSED_USER_TAKEOVER), ("aborted", S.STOPPED_KILLSWITCH),
                                          ("needs_help", S.FAILED), ("max_steps", S.FAILED), ("error", S.FAILED)])
def test_reflex_results_map_to_lifecycle_states(status, state):
    assert lc.reflex_state(status) is state


# ----------------------------------------------------------------------------------------------- checkpoints
def test_a_checkpoint_round_trips_and_bad_data_reads_as_none():
    cp = Checkpoint(goal=GOAL, parts=PARTS, completed_steps=PARTS[:1], pending_step=1, target_epoch={"title": "App"})
    back = Checkpoint.from_dict(cp.to_dict())
    assert back == cp and back.remaining == PARTS[1:]
    assert "1/3 step(s)" in back.describe() and "next: kedi yaz" in back.describe()
    assert Checkpoint.from_dict({}) is None
    assert Checkpoint.from_dict({"goal": "x", "pending_step": "nope"}) is None
    assert Checkpoint.from_dict({"goal": "x", "state": "dancing"}) is None
    assert Checkpoint.from_dict({"goal": "x", "parts": ["a"], "pending_step": 9}).pending_step == 1  # clamped


def test_only_a_paused_checkpoint_for_the_same_goal_with_steps_left_is_resumable():
    state: dict = {}
    assert lc.resumable(state, GOAL) is None and lc.checkpoint(None) is None
    lc.save_checkpoint(state, Checkpoint(goal=GOAL, parts=PARTS, pending_step=1))
    assert lc.resumable(state, "  " + GOAL.replace(" ", "  ") + " ") is not None  # spacing does not matter
    assert lc.resumable(state, "başka bir hedef") is None
    lc.save_checkpoint(state, Checkpoint(goal=GOAL, parts=PARTS, pending_step=3))
    assert lc.resumable(state, GOAL) is None  # nothing left
    lc.save_checkpoint(state, Checkpoint(goal=GOAL, parts=PARTS, pending_step=1, state=S.FAILED.value))
    assert lc.resumable(state, GOAL) is None
    lc.clear_checkpoint(state)
    assert lc.CHECKPOINT_KEY not in state


# ----------------------------------------------------------------------------------------------- the turn's outcome
def outcome(state=None, since=0.0, **kw):
    args = {"halt_reason": "", "cancelled": False, "detached": False, "todos": None, "final": "Tamam."}
    args.update(kw)
    return lc.turn_outcome(state=state, since=since, **args)


def test_a_turn_that_paused_for_confirmation_is_waiting_for_the_user_not_done():
    state: dict = {}
    started = time.time()
    lc.save_checkpoint(state, Checkpoint(goal=GOAL, parts=PARTS, pending_step=1))
    assert outcome(state, started) == "needs_user"
    assert outcome(state, started, detached=True) == "needs_user"
    # A later turn that moved on to something else is not held by the old pause.
    assert outcome(state, time.time() + 1) == "done"


def test_turn_outcome_keeps_the_other_endings():
    assert outcome(halt_reason="step_limit") == "step_limit"
    assert outcome(cancelled=True) == "stopped"
    assert outcome(detached=True, todos=[{"status": "done"}, {"status": "pending"}]) == "unfinished"
    assert outcome(detached=True, final="Devam edeyim mi?") == "needs_user"
    assert outcome(detached=True, todos=[{"status": "done"}]) == "done"
    assert outcome(final="Devam edeyim mi?") == "done"  # a chat in front is not a background task


# ----------------------------------------------------------------------------------------------- reflex resume
def scripted_agent(results):
    """A screen agent whose plan has three parts and whose per-part runs return `results` in order."""
    agent = ScreenAgent(SimpleNamespace(), SimpleNamespace(), translate=lambda g: g, settle=0)
    agent.plan = lambda g: list(PARTS)
    ran: list[str] = []
    it = iter(results)

    def run_part(goal, max_steps, inputs, notes):
        ran.append(goal)
        return ReflexResult(next(it), 1, f"{goal}: ok", [f"did {goal}"], "App", "desktop")

    agent._run = run_part
    agent._consult_loop = lambda goal, max_steps, inputs, notes, res: res
    return agent, ran


def test_a_plan_stopped_for_confirmation_says_where_and_resumes_there(monkeypatch):
    monkeypatch.setattr(agent_mod, "multi_part_goal", lambda g: True)
    agent, ran = scripted_agent(["done", "needs_confirmation"])
    res = agent.run(GOAL, max_steps=10)
    assert res.status == "needs_confirmation" and res.plan == PARTS and res.plan_at == 1
    assert ran == PARTS[:2]

    agent2, ran2 = scripted_agent(["done", "done"])
    res2 = agent2.run(GOAL, max_steps=10, plan=res.plan, start=res.plan_at)
    assert ran2 == PARTS[1:]  # step 1 is not executed again
    assert res2.status == "steps_done" and "all 3 steps" in res2.reason
    assert any("done before, skipped" in line for line in res2.log)


def test_the_reflex_tool_keeps_a_checkpoint_at_the_pause_and_resumes_from_it(monkeypatch):
    runs: list[dict] = []
    results = iter([ReflexResult("needs_confirmation", 2, "step 2 of the plan (2/3) could not be done", [], "App",
                                 "desktop", plan=list(PARTS), plan_at=1),
                    ReflexResult("steps_done", 2, "all 3 steps of the plan were done", [], "App", "desktop")])

    class Loop:
        def run(self, goal, **kw):
            runs.append(kw)
            return next(results)

    import alice.reflex.observers as observers

    monkeypatch.setattr(agent_mod, "for_context", lambda ctx, observer, allow_irreversible=False: Loop())
    monkeypatch.setattr(observers, "BrowserObserver", lambda ctx, url: SimpleNamespace())
    ctx = SimpleNamespace(state={}, decider=object(), router=object(), config=None)
    tool = meta.Reflex()

    first = tool.run(ctx, GOAL, "browser")
    assert "checkpoint kept (awaiting_confirmation): 1/3" in first.text
    cp = lc.checkpoint(ctx.state)
    assert cp is not None and cp.completed_steps == PARTS[:1] and cp.pending_step == 1
    assert cp.target_epoch == {"title": "App", "location": "desktop"}
    assert lc.waiting_for_user(ctx.state)

    second = tool.run(ctx, GOAL, "browser", allow_irreversible=True)
    assert runs[1]["plan"] == PARTS and runs[1]["start"] == 1
    assert "checkpoint" not in second.text and lc.checkpoint(ctx.state) is None


def test_a_one_piece_goal_that_pauses_still_waits_for_the_user(monkeypatch):
    import alice.reflex.observers as observers

    class Loop:
        def run(self, goal, **kw):
            assert "plan" not in kw
            return ReflexResult("needs_login", 1, "a sign-in screen appeared", [], "Site", "https://x.test")

    monkeypatch.setattr(agent_mod, "for_context", lambda ctx, observer, allow_irreversible=False: Loop())
    monkeypatch.setattr(observers, "BrowserObserver", lambda ctx, url: SimpleNamespace())
    ctx = SimpleNamespace(state={}, decider=object(), router=object(), config=None)
    meta.Reflex().run(ctx, "mesajları aç", "browser")
    cp = lc.checkpoint(ctx.state)
    assert cp is not None and cp.state == "paused_user_takeover" and cp.parts == ["mesajları aç"]
    assert lc.waiting_for_user(ctx.state)
