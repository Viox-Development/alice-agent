"""The ordinary "Hey Alice" on Gemini: which model it uses (#1598), and a short list of tools with the rest one step away
(#1599). The service is scripted."""

from __future__ import annotations

import json
import time
from types import SimpleNamespace as NS

import pytest

from alice.config import default_config_dict
from alice.tools.base import Tool, ToolResult, obj
from alice.voice import live, live_models
from alice.voice.live import OLD_DEFAULTS, OLDER_MODELS, VOICE_TOOLS, LiveError, LiveSession
from tests.conftest import tool_call
from tests.test_agent import make_agent


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-0000")
    monkeypatch.setattr(live_models, "look", lambda key: None)
    monkeypatch.setattr(LiveSession, "_refused", {})
    live_models._reset()
    yield
    live_models._reset()


def session(answer=lambda model: {"setupComplete": {}}, log=None, **voice):
    """`answer(model)` is what the service says to a setup; an exception is raised."""
    asked = []

    class Ws:
        def send(self, raw):
            asked.append(json.loads(raw)["setup"]["model"].split("/")[1])

        def recv(self, timeout=None):
            got = answer(asked[-1])
            if isinstance(got, Exception):
                raise got
            return json.dumps(got)

        def close(self): ...

    agent = NS(messages=[{"role": "system", "content": "s"}], ctx=NS(state={}, config=None), ui=None, tools={}, tool_specs=lambda: [])
    s = LiveSession(NS(data={"voice": voice, "providers": {}}), agent, connect=lambda *a, **k: Ws(), log=(log if log is not None else []).append)
    return s, asked


def test_the_newest_model_is_used_and_names_of_ones_own_win():
    s, asked = session()
    s._open()
    assert asked == ["gemini-live-1"] and s.model == "gemini-live-1"
    s, asked = session(live_models=list(OLD_DEFAULTS[0]))  # written by an older version, not chosen
    s._open()
    assert asked == ["gemini-live-1"]
    s, asked = session(live_models=["gemini-3.8-live"])
    s._open()
    assert asked == ["gemini-3.8-live"]
    assert default_config_dict()["voice"]["live_models"] == "auto"


def test_one_that_refuses_the_setup_is_followed_by_the_next_and_not_asked_again_for_a_while():
    s, asked = session(lambda m: {"error": "unknown field"} if m == "gemini-live-1" else {"setupComplete": {}})
    s._open()
    s._open()
    assert asked == ["gemini-live-1", "gemini-4-live", "gemini-4-live"]
    assert live_models.models(None)[0] == "gemini-live-1"  # the one-model mode sends another setup: its business


def test_a_limit_counts_for_both_ways():
    s, asked = session(lambda m: ConnectionError("1011 quota exceeded: PerDay") if m == "gemini-live-1" else {"setupComplete": {}})
    s._open()
    assert s.model == "gemini-4-live" and live_models.models(None)[0] == "gemini-4-live"
    live_models.rest("gemini-4-live")
    assert s._order()[:1] == ["gemini-3.8-live"] and s._order()[-2:] == OLDER_MODELS


def test_an_empty_balance_asks_one_model_and_then_none():
    s, asked = session(lambda m: ConnectionError("1011 Your prepayment credits are depleted."))
    with pytest.raises(LiveError):
        s._open()
    assert len(asked) == 1
    with pytest.raises(LiveError) as e:
        s._open()
    assert len(asked) == 1 and e.value.limited


def test_how_long_it_took_to_open_and_how_large_it_is_are_logged():
    log = []
    session(log=log)[0]._open()
    assert any("live session opened in" in line and "tools" in line for line in log)


def test_the_list_in_the_settings_is_the_one_in_the_code():
    assert tuple(default_config_dict()["voice"]["live_tools"]) == VOICE_TOOLS


class Blender(Tool):
    name, description, risk = "blender", "3D work in Blender", "read"
    parameters = obj({"action": {"type": "string"}}, ["action"])

    def __init__(self):
        self.did = []

    def run(self, ctx, action):
        self.did.append(action)
        return ToolResult("cube.blend saved")


def test_a_job_for_a_tool_the_live_model_does_not_have_is_really_done(workdir):
    """Blender once was made with run_command, windowless, because the live model never saw the Blender tool."""
    agent, provs, _ = make_agent([tool_call("blender", {"action": "cube"}), "Küpü yaptım, Blender'da açık."], workdir)
    blender = Blender()
    agent.tools["blender"] = blender
    s = LiveSession(NS(data={"voice": {}, "providers": {}}), agent)
    assert "blender" not in {d["function"]["name"] for d in s._specs()} and "job" in live.THINK_DECL["parameters"]["properties"]
    s._turn = {}
    sent = []
    s._run_think(NS(send=lambda d: sent.append(json.loads(d))), {"id": "t1", "name": "think", "args": {"question": "Blender'da küp yap", "job": True}})
    end = time.monotonic() + 10
    while not sent and time.monotonic() < end:
        time.sleep(0.02)
    assert blender.did == ["cube"] and "Küpü yaptım" in sent[0]["toolResponse"]["functionResponses"][0]["response"]["result"]
    assert s._turn["ok"] == 1
    assert "think with job=true" in s._setup("m")["setup"]["systemInstruction"]["parts"][0]["text"]


def test_a_job_that_ends_late_is_still_told(workdir, monkeypatch):
    agent, _, _ = make_agent(["x"], workdir)
    s = LiveSession(NS(data={"voice": {}, "providers": {}}), agent)
    s.think_timeout, told = 0.05, []
    monkeypatch.setattr(live, "THINK_STALE", 0.0)
    s.think_job = lambda q, c="": time.sleep(0.3) or "Bitti."
    s.announce = told.append
    s._run_think(NS(send=lambda d: (_ for _ in ()).throw(ConnectionError()) if "clientContent" in d else None),
                 {"id": "t", "name": "think", "args": {"question": "uzun iş", "job": True}})
    end = time.monotonic() + 5
    while not told and time.monotonic() < end:
        time.sleep(0.02)
    assert told and told[0].endswith(": Bitti.")
