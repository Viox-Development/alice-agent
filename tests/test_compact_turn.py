"""Summarizing in the middle of a chat: a failed try waits a few steps, and the running turn keeps its rewind point."""

from __future__ import annotations

from alice.providers.router import AllProvidersFailed
from tests.test_agent_internals import _long_chat, make_agent


def test_failed_summary_is_not_tried_again_at_every_step(workdir, monkeypatch):
    agent, _, _ = make_agent(workdir, compact_at_tokens=16000, compact_shared_cache=False)
    _long_chat(agent, turns=12)
    calls = []

    def down(*args, **kwargs):
        calls.append(1)
        raise AllProvidersFailed("brain", ["a:m: down"])

    monkeypatch.setattr(agent.router, "chat", down)
    for _ in range(6):
        assert agent._maybe_compact() is False
    assert len(calls) == 1
    agent._maybe_compact()  # the wait is over
    assert len(calls) == 2
    agent._maybe_compact(force=True)  # does not fit at all: no waiting
    assert len(calls) == 3
