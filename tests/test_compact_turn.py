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


def _running_turn(agent):
    agent.busy = True
    before = agent.checkpoints[len(agent.messages)] = {"old.txt": None}
    agent.ctx.state["checkpoint"] = before
    agent._turn_msg = {"role": "user", "content": "do it"}
    agent.messages.append(agent._turn_msg)
    return before


def test_running_turn_keeps_its_rewind_point_at_the_new_number(workdir):
    agent, _, _ = make_agent(workdir, script=["# Summary\nshort but real summary"], compact_at_tokens=16000,
                             compact_shared_cache=False)
    _long_chat(agent, turns=12)
    running = _running_turn(agent)
    assert agent._maybe_compact(force=True) is True
    (idx, entry), = agent.checkpoints.items()
    assert entry is running and agent.ctx.state["checkpoint"] is running
    assert agent.messages[idx] is agent._turn_msg


def test_folded_turn_message_records_under_the_summary(workdir):
    agent, _, _ = make_agent(workdir, script=["# Summary\nshort but real summary"], compact_at_tokens=16000,
                             compact_shared_cache=False)
    _long_chat(agent, turns=2)
    running = _running_turn(agent)
    for i in range(12):  # a long tool chain: the cut falls after the user's message
        agent.messages.append({"role": "assistant", "content": f"step {i} " + "z" * 4000})
    assert agent._maybe_compact(force=True) is True
    assert agent._turn_msg not in agent.messages
    assert list(agent.checkpoints) == [1] and agent.checkpoints[1] is running
    assert agent.messages[1]["role"] == "user"
