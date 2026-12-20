"""Bounded retry, stuck detection and the recovery ladder (issue #1364)."""

from __future__ import annotations

from alice.reflex.agent import LOOP_MAX, ScreenAgent
from alice.reflex.recovery import FailureKind, RecoveryLadder, classify, stuck_report
from alice.reflex.verify import failed, unverified, verified
from alice.tools.base import ToolError
from tests.bench.scenarios import ScriptedDecider
from tests.fixtures.fixture_app import SEARCH_FIELD, FixtureApp, FixtureObserver


class ModeRefusal(ToolError):
    kind = "guide_mode_refusal"


# ------------------------------------------------------------------------------------------- the ladder
def test_classify_errors_and_outcomes():
    assert classify(error=ModeRefusal("guide_mode_refusal: click")) is FailureKind.MODE_REFUSED
    assert classify(error=ToolError("stale_target: the window closed")) is FailureKind.STALE_TARGET
    assert classify(error=ToolError("off_target_window: focus moved")) is FailureKind.OFF_TARGET
    assert classify(error=RuntimeError("COM error")) is FailureKind.FAILED
    assert classify(outcome=verified("click", "ok")) is None
    assert classify(outcome=unverified("type_text", "x")) is FailureKind.UNVERIFIED
    assert classify(outcome=failed("click", "x")) is FailureKind.FAILED
    assert classify(outcome=None, changed=False) is FailureKind.NO_EFFECT
    assert classify(outcome=unverified("type_text", "x"), expected="12*34=", read_back="9912*34=") is \
        FailureKind.DIRTY_STATE


def test_mode_refusal_stops_at_once_and_is_never_retried():
    ladder = RecoveryLadder()
    step = ladder.next("k", FailureKind.MODE_REFUSED, "guide mode")
    assert step.stop and step.status == "refused" and "not retried" in step.reason
    assert ladder.rung_of("k") == 0


def test_unverified_climbs_reread_escalate_consult_stop():
    ladder = RecoveryLadder()
    assert [ladder.next("k", FailureKind.UNVERIFIED).rung for _ in range(5)] == \
           ["reread", "escalate", "consult", "stop", "stop"]
    ladder.reset("k")
    assert ladder.next("k", FailureKind.UNVERIFIED).rung == "reread"


def test_ladder_without_escalation_or_consult():
    ladder = RecoveryLadder(can_escalate=False, can_consult=False)
    assert [ladder.next("k", FailureKind.NO_EFFECT).rung for _ in range(3)] == ["reread", "stop", "stop"]
    assert RecoveryLadder(can_escalate=False).next("d", FailureKind.DIRTY_STATE).rung == "reread"


def test_dirty_state_escalates_first_and_moved_targets_reread_once():
    ladder = RecoveryLadder()
    assert ladder.next("d", FailureKind.DIRTY_STATE).rung == "escalate"
    assert [ladder.next("s", FailureKind.STALE_TARGET).rung for _ in range(3)] == ["reread", "stop", "stop"]


def test_stuck_report_says_what_failed_and_where():
    text = stuck_report("type lofi", "Notepad", "type_text", "Edit 'Name'", FailureKind.UNVERIFIED, "field empty")
    assert text.startswith("stuck in 'Notepad': type_text on Edit 'Name' did not work (unverified: field empty)")


# ------------------------------------------------------------------------------------------- in the agent
def run(app, script, goal="Type 12*34= into the Search field", inputs=None, **agent_kw):
    obs = FixtureObserver(app)
    decider = ScriptedDecider(script)
    agent = ScreenAgent(obs, decider, settle=0)
    for k, v in agent_kw.items():
        setattr(agent, k, v)
    res = agent.run(goal, max_steps=10, inputs=inputs or {"search": "12*34="})
    return res, obs, decider


def test_calculator_style_dirty_field_is_cleared_and_typed_again():
    app = FixtureApp(query="99", append_typing=True)  # the app appends instead of replacing: '99' + '12*34='
    res, _obs, _d = run(app, [{"action": "type_text", "item": "Edit 'Search'"}, {"done": 0.95}])
    assert res.status == "done" and app.query == "12*34="
    assert any("recovery: escalate (dirty_state)" in line for line in res.log)
    assert [e[0] for e in app.events].count("set_text") == 1  # the failed way was not repeated


def test_dirty_field_without_an_escalation_path_never_ends_done():
    class NoEscalation(FixtureObserver):
        act_escalated = None  # type: ignore[assignment]

    app = FixtureApp(query="99", append_typing=True)
    obs = NoEscalation(app)
    res = ScreenAgent(obs, ScriptedDecider([{"action": "type_text", "item": "Edit 'Search'"}, {"done": 0.95}]),
                      settle=0).run("Type 12*34= into the Search field", max_steps=10, inputs={"search": "12*34="})
    assert res.status == "needs_help" and "dirty_state" in res.reason and "9912*34=" in res.reason


def test_mode_refused_shortcut_stops_in_one_turn():
    class GuideObserver(FixtureObserver):
        def act(self, action, item=None, text="", keys="", drop=None):
            if action in ("press_key", "type_keys", "click", "type_text"):
                raise ModeRefusal(f"guide_mode_refusal: {action} is not allowed in Guide mode")
            super().act(action, item, text, keys, drop)

    app = FixtureApp()
    obs = GuideObserver(app)
    decider = ScriptedDecider([{"action": "press_key", "key": "ctrl+s"}])
    res = ScreenAgent(obs, decider, settle=0).run("save with ctrl+s", max_steps=10)
    assert res.status == "refused" and decider.calls == 1 and app.events == []
    assert "not retried" in res.reason


def test_moved_target_rereads_once_then_stops():
    class Moving(FixtureObserver):
        def __init__(self, app, fails):
            super().__init__(app)
            self.fails = fails

        def act(self, action, item=None, text="", keys="", drop=None):
            if self.fails:
                self.fails -= 1
                raise ToolError("stale_target: the window closed after the screen was read")
            super().act(action, item, text, keys, drop)

    app = FixtureApp(query="old", result="Results for 'old'")
    res = ScreenAgent(Moving(app, 1), ScriptedDecider([{"action": "click", "item": "Button 'Clear'"},
                                                       {"action": "click", "item": "Button 'Clear'"}, {"done": 0.95}]),
                      settle=0).run("Clear the search, then check", max_steps=10)
    assert res.status == "done" and any("reading the screen again" in line for line in res.log)
    app = FixtureApp()
    res = ScreenAgent(Moving(app, 5), ScriptedDecider([{"action": "click", "item": "Button 'Clear'"}]),
                      settle=0).run("Clear the search, then check", max_steps=10)
    assert res.status == "needs_help" and res.reason.startswith("stuck") and "stale_target" in res.reason


def test_identical_failed_action_never_repeats_more_than_loop_max():
    app = FixtureApp(drop_typing=True)  # every way of typing is lost
    res, _obs, decider = run(app, [{"action": "type_text", "item": "Edit 'Search'"}], goal="Type lofi into Search",
                             inputs={"search": "lofi"})
    assert res.status in ("needs_help", "unverified") and app.query == ""
    assert [e[0] for e in app.events].count("set_text") <= LOOP_MAX
    assert decider.calls <= 4


def test_escalation_is_off_in_modes_that_forbid_the_keyboard():
    app = FixtureApp(query="99", append_typing=True)
    res, _obs, _d = run(app, [{"action": "type_text", "item": "Edit 'Search'"}, {"done": 0.95}],
                        execution_mode="background")
    assert res.status == "needs_help" and app.query == "9912*34="
    assert not any(e[0] == "press" for e in app.events)


def test_verified_move_resets_its_ladder():
    app = FixtureApp()
    res, _obs, _d = run(app, [{"action": "type_text", "item": "Edit 'Search'"}, {"done": 0.95}],
                        goal="Type lofi into Search", inputs={"search": "lofi"})
    assert res.status == "done" and app.query == "lofi" and SEARCH_FIELD
