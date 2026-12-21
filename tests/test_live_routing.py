"""ALICE Live does not wait for routing (#1583): the light tier starts at once while Jev is asked, a hard request
overtakes a model that has said nothing yet, and the tier holds from the next step on. Other chats wait as before."""

from __future__ import annotations

import threading
import time

import pytest

from alice.agent import Agent, NullUI
from alice.providers import jev_route
from alice.providers.jev_route import Route
from alice.providers.router import Router
from alice.permissions import Permissions
from alice.tools.base import Tool, ToolContext, ToolResult, obj
from tests.conftest import FakeProvider, make_config


class Streams(FakeProvider):
    """Its script gets `say` (a piece of the answer) and `call` (a tool call is on the way), as the stream does."""

    def chat_stream(self, model, messages, on_delta, tools=None, cancel=None, on_reasoning=None, on_tool=None, **kw):
        res = self.chat(model, messages, tools, say=on_delta, call=on_tool)
        if res.text:
            on_delta(res.text)
        return res


class Look(Tool):
    name = "look"
    description = "d"
    parameters = obj({})

    def run(self, ctx):
        return ToolResult("seen")


LOOK = {"content": "", "tool_calls": [{"id": "1", "type": "function", "function": {"name": "look", "arguments": "{}"}}]}


@pytest.fixture
def live(tmp_path, monkeypatch):
    """(agent, asked): an agent of the Live bar whose models are scripted by name, and what was asked in which order."""
    monkeypatch.setattr(jev_route, "ready", lambda cfg: True)
    asked: list[str] = []
    answers: dict[str, object] = {}

    def model(name, messages, tools, **kw):
        asked.append(name)
        said = answers.get(name, name + " answers")
        return said(**kw) if callable(said) else said

    cfg = make_config({"brain": ["a:brain"], "fast": ["a:light"]})
    cfg.data["routing"].update(enabled=True, strong=["a:strong"], light=[])
    router = Router(cfg, provider_factory=lambda pc: Streams("a", model))
    agent = Agent(cfg, router, [Look()], ToolContext(cwd=tmp_path, config=cfg, router=router), Permissions("yolo"), NullUI())
    agent.profile, agent.stream, agent.finish_nudges = "live", True, 0
    return agent, asked, answers


def jev(monkeypatch, tier, after=0.0):
    """Jev answers `tier`, `after` this many seconds or once the event is set."""
    def route(config, text, prev, log=None):
        after.wait(5) if isinstance(after, threading.Event) else time.sleep(after)
        return Route(tier, "code job" if tier == "strong" else "medium", latency=0.3)

    monkeypatch.setattr(jev_route, "route", route)


def test_the_first_model_starts_before_jev_answers(live, monkeypatch):
    agent, asked, _ = live
    late = threading.Event()
    jev(monkeypatch, "strong", late)
    t0 = time.monotonic()
    assert agent.run_turn("hava nasıl") == "light answers" and asked == ["light"]
    assert time.monotonic() - t0 < 2
    late.set()
    assert agent.role == "brain" and agent._routing is None  # an answer after the turn changes nothing


def test_a_hard_request_overtakes_a_model_that_has_said_nothing(live, monkeypatch):
    agent, asked, answers = live
    jev(monkeypatch, "strong", 0.1)
    go = threading.Event()

    def slow(say, **_kw):
        go.wait(5)
        say("too late")  # the call that was given up goes on by itself; nobody hears it
        return "light answers"

    answers["light"] = slow
    assert agent.run_turn("bu projeyi baştan yaz") == "strong answers" and asked == ["light", "strong"]
    go.set()
    time.sleep(0.1)
    assert "too late" not in str(agent.ui.events) and "too late" not in str(agent.messages)
    assert [m["role"] for m in agent.messages[1:]] == ["user", "assistant"]


def test_once_it_talks_it_is_not_cut_off(live, monkeypatch):
    agent, asked, answers = live
    known = threading.Event()
    jev(monkeypatch, "strong", known)

    def talks(say, **_kw):
        say("Yarın ")
        known.set()
        time.sleep(0.3)
        return "Yarın güneşli"

    answers["light"] = talks
    assert agent.run_turn("yarın hava nasıl") == "Yarın güneşli" and asked == ["light"]


@pytest.mark.parametrize("tier, then", [("strong", "strong"), ("normal", "brain"), ("light", "light")])
def test_the_tier_holds_from_the_next_step(live, monkeypatch, tier, then):
    agent, asked, answers = live
    known = threading.Event()
    jev(monkeypatch, tier, known)
    turns = iter([LOOK, "light answers"])

    def light(call, **_kw):
        said = next(turns)
        if said is LOOK:
            call("look", 1)  # its call is on the way: no longer silent
            known.set()
            time.sleep(0.2)
        return said

    answers["light"] = light
    assert agent.run_turn("şu işi yap") == then + " answers" and asked == ["light", then]


def test_a_jev_error_leaves_the_turn_where_it_is(live, monkeypatch):
    agent, asked, answers = live
    monkeypatch.setattr(jev_route, "route", lambda *a, **k: Route("normal", "jev error"))
    turns = iter([LOOK, "light answers"])
    answers["light"] = lambda **kw: time.sleep(0.05) or next(turns)
    assert agent.run_turn("şu işi yap") == "light answers" and asked == ["light", "light"]


def test_without_jev_live_keeps_todays_chain(live, monkeypatch):
    agent, asked, _ = live
    monkeypatch.setattr(jev_route, "ready", lambda cfg: False)
    monkeypatch.setattr(jev_route, "route", lambda *a, **k: Route("normal", "no TypeSafe key"))
    assert agent.run_turn("selam") == "brain answers" and asked == ["brain"]


def test_other_chats_wait_for_the_answer_as_before(live, monkeypatch):
    agent, asked, _ = live
    agent.profile = ""
    jev(monkeypatch, "strong", 0.2)
    assert agent.run_turn("bu kodu düzelt") == "strong answers" and asked == ["strong"]


def test_a_model_picked_by_hand_is_left_alone(live, monkeypatch):
    agent, asked, _ = live
    jev(monkeypatch, "strong")
    agent.router.role_overrides["brain"] = ["a:mine"]
    assert agent.run_turn("bu kodu düzelt") == "mine answers" and asked == ["mine"]


def test_a_long_chat_with_a_warm_cache_starts_on_its_model(live, monkeypatch):
    agent, asked, _ = live
    jev(monkeypatch, "light")
    agent._last_turn_role, agent._last_call_at = "brain", time.monotonic()
    agent.context_tokens = lambda: 20000
    assert agent.run_turn("teşekkürler") == "brain answers" and asked == ["brain"]


def test_what_routing_took_is_in_the_timing_log_and_was_not_waited_for(live, monkeypatch):
    from alice.voice import latency

    agent, asked, _answers = live
    done = threading.Event()

    def slow(*a, **k):
        assert done.wait(20)
        time.sleep(0.05)
        return Route("light", "simple")

    monkeypatch.setattr(jev_route, "route", slow)
    assert agent.run_turn("hava nasıl") == "light answers" and not latency.load()  # Jev is still thinking
    done.set()
    end = time.monotonic() + 20
    while not latency.load() and time.monotonic() < end:
        time.sleep(0.01)
    row = latency.load()[0]
    assert row["kind"] == "routing" and row["s"] >= 0.04 and row["tier"] == "light"
    assert "did not wait for it" in latency.summary()
