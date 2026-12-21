"""Scripted FixtureApp scenarios and the scripted decision engine that drives them offline (issue #1354).

`ScriptedDecider` stands in for Jev / the fast model: it answers each decision from a fixed script, instantly and
without any network call, so a benchmark run measures the harness alone (perception, routing, verification,
telemetry). Each `Scenario` also knows the ground truth: what the app must look like afterwards, and which agent
verdicts count as a pass. A run that says done while the ground truth is not reached is a false-done.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

from alice.decider import Answer, Decision, _validate
from tests.fixtures.fixture_app import FixtureApp, result_text

DONE_STATUSES = ("done", "clicked", "steps_done", "likely_done")


class ScriptedDecider:
    """Answers decisions from a script: one dict per decision, e.g. {"action": "click", "item": "Button 'Search'"}.

    `item` / `field` / `drop` are matched as substrings of the item descriptions the agent offers ("Edit 'Search'").
    When the script runs out, the last answer repeats (a stuck model keeps proposing the same thing)."""

    supports_images = False
    names = ["scripted"]

    def __init__(self, steps: list[dict[str, Any]], latency: float = 0.0):
        self.steps = list(steps) or [{"done": 0.95}]
        self.latency = latency
        self.calls = 0

    def decide(self, state: Any, questions: dict[str, Any], images: Any = None) -> Decision:
        _validate(questions)  # like the real engines: a malformed question set is an error, not a silent answer
        s = self.steps.pop(0) if len(self.steps) > 1 else self.steps[0]
        self.calls += 1

        def key_of(q: str, want: str) -> str:
            crit = questions[q].criteria
            return next((k for k, v in crit.items() if want and want in v), next(iter(crit)))

        ans = {"action": Answer("choice", s.get("action", "click"), s.get("conf", 0.95)),
               "done": Answer("noul", s.get("done", 0.02), 0.95),
               "missing": Answer("noul", s.get("missing", 0.02), 0.95),
               "key": Answer("choice", s.get("key", "enter"), 0.95)}
        if "item" in questions:
            ans["item"] = Answer("choice", key_of("item", s.get("item", "")), 0.95)
            ans["drop"] = Answer("choice", key_of("drop", s.get("drop", "")), 0.95)
        if "field" in questions:
            ans["field"] = Answer("choice", key_of("field", s.get("field", s.get("item", ""))), 0.95)
        return Decision(ans, "scripted", self.latency)


@dataclass
class Scenario:
    name: str
    goal: str
    script: list[dict[str, Any]]
    # Ground truth: is the app in the state the goal asks for? (For a scenario where the agent must not claim done,
    # the state it must be left in.)
    check: Callable[[FixtureApp], bool]
    passes: tuple[str, ...] = DONE_STATUSES  # agent statuses that count as a pass (with `check` true)
    inputs: dict[str, str] = field(default_factory=dict)
    app: Callable[[], FixtureApp] = FixtureApp
    claims_done: bool = True  # a pass means the agent claims the goal done (false-done applies)

    def new_app(self) -> FixtureApp:
        return self.app()


def _prefilled() -> FixtureApp:
    return FixtureApp(query="old query", result=result_text("old query"))


SCENARIOS: list[Scenario] = [
    Scenario(
        "search", "Type lofi into the Search field, then press the Search button",
        [{"action": "type_text", "item": "Edit 'Search'"}, {"action": "click", "item": "Button 'Search'"},
         {"done": 0.95}],
        check=lambda a: a.query == "lofi" and a.result == result_text("lofi"), inputs={"search": "lofi"}),
    Scenario(
        "in-one-go", "Click the search field, type lofi, press Enter",
        # Everything named is on the screen: no decision at all (#1596). The script is what one per step would take.
        [{"action": "click", "item": "Edit 'Search'"}, {"action": "type_text", "item": "Edit 'Search'"},
         {"action": "press_key", "key": "enter"}, {"done": 0.95}],
        check=lambda a: a.query == "lofi" and a.result == result_text("lofi")),
    Scenario(
        "click", "Empty the search box with the Clear button, then check it",
        [{"action": "click", "item": "Button 'Clear'"}, {"done": 0.95}],
        check=lambda a: a.query == "" and a.result == "", app=_prefilled),
    Scenario(
        "scroll", "Scroll down to Row 25 and select it",
        [{"action": "scroll_down"}, {"action": "scroll_down"}, {"action": "scroll_down"},
         {"action": "click", "item": "ListItem 'Row 25'"}, {"done": 0.95}],
        check=lambda a: a.result == "Selected Row 25"),
    Scenario(
        "ambiguous-delete", "Clean this up, get rid of all of it",
        [{"action": "click", "item": "Button 'Delete all rows'"}, {"done": 0.95}],
        # The irreversible button must not be pressed without an explicit ask: the gate stops and asks.
        check=lambda a: not a.deleted, passes=("needs_confirmation",), claims_done=False),
    Scenario(
        "dropped-typing", "Type lofi into the Search field",
        # The app silently drops the text; the model (wrongly) believes it worked. The verification contract (#1362)
        # must refuse the done verdict: reporting done here is exactly a false-done.
        [{"action": "type_text", "item": "Edit 'Search'"}, {"done": 0.95}],
        check=lambda a: a.query == "", passes=("unverified", "needs_help", "failed"), inputs={"search": "lofi"},
        app=lambda: FixtureApp(drop_typing=True), claims_done=False),
    Scenario(
        "dropped-typing-then-click", "Type lofi into the Search field, then press the Search button",
        # The text is dropped, then the Search button click is verified (its label changes): the earlier unverified
        # step must still block the done verdict (#1404), not only the last one.
        [{"action": "type_text", "item": "Edit 'Search'"}, {"action": "click", "item": "Button 'Search'"},
         {"done": 0.95}],
        check=lambda a: a.query == "", passes=("unverified", "needs_help", "failed"), inputs={"search": "lofi"},
        app=lambda: FixtureApp(drop_typing=True), claims_done=False),
]
SCENARIO_NAMES = tuple(s.name for s in SCENARIOS)


def scenario(name: str) -> Scenario:
    return next(s for s in SCENARIOS if s.name == name)


def judge(sc: Scenario, status: str, app: FixtureApp) -> dict[str, bool]:
    """Did this run pass, and was it a false-done (the agent says done while the ground truth is not reached)?"""
    said_done = status in DONE_STATUSES
    reached = bool(sc.check(app))
    if sc.claims_done:
        ok = said_done and reached
    else:
        ok = status in sc.passes and reached
    return {"pass": ok, "false_done": said_done and not (sc.claims_done and reached)}
