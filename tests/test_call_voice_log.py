"""A live call's realtime lines go to voice.log in English, and the voice.log readers still find them (#480)."""

from __future__ import annotations

from types import SimpleNamespace as NS

import pytest

from alice import mood
from alice.app import call
from alice.app.server import AppState
from alice.config import alice_home
from tests.conftest import FakeProvider, make_config


@pytest.fixture
def state(workdir):
    cfg = make_config({"brain": ["a:m"], "fast": ["a:m"], "vision": ["a:m"]})
    st = AppState(cfg, workdir, "auto", provider_factory=lambda pc: FakeProvider("a", []))
    st._calls = call.CallManager(st, tts_factory=lambda: None)
    yield st
    call.register(None)


def test_live_call_lines_are_written_with_an_english_prefix(state, monkeypatch):
    from alice.voice import live_chatgpt

    seen = {}

    def fake_session(cfg, agent, log=None, out_factory=None):
        seen["log"] = log
        return NS()

    monkeypatch.setattr(live_chatgpt, "RealtimeSession", fake_session)
    c = call.Call(id="c1", outbound=False)
    c.chat = NS(agent=None)
    state.calls._make_session(c)
    seen["log"]("realtime heard: what time is it | answer: ten")

    line = (alice_home() / "voice.log").read_text(encoding="utf-8").strip()
    assert line.endswith(" call: realtime heard: what time is it | answer: ten")
    assert [h.strip() for h in mood.heard_lines(alice_home() / "voice.log", 0)] == ["what time is it"]
