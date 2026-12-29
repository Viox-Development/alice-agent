"""The hidden follow-ups after an answer (evidence check, vault reminder) and a step with several calls that is cut short."""

from __future__ import annotations

import pytest

from alice.session import STOPPED
from tests.conftest import tool_call
from tests.test_agent import make_agent


def _claiming_agent(workdir, script, monkeypatch, **cfg):
    agent, provs, ui = make_agent(script, workdir, **cfg)
    notes = []
    monkeypatch.setattr(agent, "_unverified", lambda text: notes.append(text) or ("check it" if len(notes) == 1 else ""))
    return agent, provs, ui


def _read(cid="c1"):
    return tool_call("read_file", {"path": "a.txt"}, cid=cid)


def _during_tool(agent, monkeypatch, nth, do):
    real, seen = agent._run_tools, []

    def run(calls):
        real(calls)
        seen.append(1)
        if len(seen) == nth:
            do()

    monkeypatch.setattr(agent, "_run_tools", run)


@pytest.mark.parametrize("folded", [False, True])
def test_compaction_in_a_hidden_round_removes_only_that_round(workdir, monkeypatch, folded):
    (workdir / "a.txt").write_text("x", encoding="utf-8")
    agent, _, _ = _claiming_agent(workdir, [_read(), "It is done.", _read("c2"), "OK"], monkeypatch)
    for i in range(6):
        agent.messages += [{"role": "user", "content": f"old {i}"}, {"role": "assistant", "content": f"reply {i}"}]

    def compacted():  # what summarizing does to the list: everything before a cut becomes one summary
        at = next(i for i, m in enumerate(agent.messages) if m is agent._turn_msg)
        cut = len(agent.messages) - 2 if folded else at
        monkeypatch.setattr(agent, "_shared_summary", lambda *a: "# Summary\nshort but real summary")
        monkeypatch.setattr("alice.agent.estimate_tokens",
                            lambda msgs, *a: 0 if len(msgs) <= len(agent.messages) - cut else 10**9)
        assert agent._maybe_compact(force=True)

    _during_tool(agent, monkeypatch, 2, compacted)
    assert agent.run_turn("do it") == "It is done."
    text = [str(m.get("content")) for m in agent.messages]
    assert not any("check it" == t for t in text)
    assert not any(m.get("tool_call_id") == "c2" for m in agent.messages)
    if not folded:
        assert agent._turn_msg in agent.messages and text[-1] == "It is done."
        assert agent.messages[agent._turn_start] is agent._turn_msg
    assert agent.messages[-1]["role"] == "assistant"


def test_writing_during_the_check_gives_only_the_new_reply(workdir, monkeypatch):
    (workdir / "a.txt").write_text("x", encoding="utf-8")
    agent, _, _ = _claiming_agent(workdir, [_read(), "It is done.", _read("c2"), "Sure, the second one."], monkeypatch)
    _during_tool(agent, monkeypatch, 2, lambda: agent.steer("and the second one?"))
    assert agent.run_turn("do it") == "Sure, the second one."


def test_stop_in_a_hidden_round_does_not_call_the_answered_request_undone(workdir, monkeypatch):
    (workdir / "a.txt").write_text("x", encoding="utf-8")
    agent, _, _ = _claiming_agent(workdir, [_read(), "It is done.", _read("c2")], monkeypatch)
    _during_tool(agent, monkeypatch, 2, agent.cancel.set)
    assert agent.run_turn("do it") == "It is done."
    assert agent.messages[-1]["content"] == "It is done."


@pytest.mark.parametrize("error", [KeyboardInterrupt, RuntimeError])
def test_calls_that_ran_keep_their_result_when_a_later_one_breaks_the_step(workdir, monkeypatch, error):
    two = {"content": "", "tool_calls": [
        {"id": f"c{i}", "type": "function", "function": {"name": "write_file",
                                                         "arguments": '{"path": "%d.txt", "content": "x"}' % i}}
        for i in (1, 2)]}
    agent, _, ui = make_agent([two], workdir)
    real = ui.tool_start

    def start(call_id, name, summary):
        if call_id == "c2":
            raise error
        real(call_id, name, summary)

    monkeypatch.setattr(ui, "tool_start", start)
    if error is RuntimeError:
        with pytest.raises(error):
            agent.run_turn("write both")
    else:
        agent.run_turn("write both")
    results = {m["tool_call_id"]: m["content"] for m in agent.messages if m["role"] == "tool"}
    assert STOPPED not in results["c1"] and results["c2"] == STOPPED
