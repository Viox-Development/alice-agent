"""Steps that wait while "Hey Alice" runs another one: a step the user has moved on from is not run (#1606)."""

from __future__ import annotations

import queue
import threading
from types import SimpleNamespace

import pytest

from alice.modes import drive
from alice.modes.interject import Interjection
from alice.tools.base import ToolResult
from tests.test_live_paths import ScriptWS as WS, agent_ns, offline, session  # noqa: F401 - the fixture


def call(cid, name="windows", **args):
    return {"id": cid, "name": name, "args": args or {"action": "focus", "title": cid}}


def heard(text):
    return {"serverContent": {"inputTranscription": {"text": text}}}


def conversation(*meanwhile, calls=("a", "b")):
    """The service asks for `calls` in one answer; while the first runs, it sends `meanwhile`."""
    ws = WS()
    agent = agent_ns(interjection=Interjection(list))
    ran: list[str] = []
    s, logs = session(ws, agent)
    s.STOP_SETTLE = 0.05

    def execute(batch):
        import json

        ran.append(json.loads(batch[0]["function"]["arguments"])["title"])
        if len(ran) == 1:
            for m in meanwhile:
                ws.inbox.put(m)
            done.wait(0.4)  # the reader takes them in, and "dur" settles
            try:
                drive.hear_out(SimpleNamespace(state={"agent": agent}))
            except drive.JobStopped as e:
                return [ToolResult(str(e), is_error=True)]
        return [ToolResult("ok")]

    done = threading.Event()
    agent._execute_calls = execute
    ws.script = [{"toolCall": {"functionCalls": [call(c) for c in calls]}}]
    s.converse("merhaba", queue.Queue(), threading.Event())
    results = {r["id"]: r["response"]["result"] for m in ws.sent for r in (m.get("toolResponse") or {}).get("functionResponses", [])}
    return ran, results, logs


def test_a_call_the_service_cancels_while_it_waits_is_not_run():
    ran, results, logs = conversation(heard("yok, öbürü"), {"serverContent": {"interrupted": True}},
                                      {"toolCallCancellation": {"ids": ["b"]}})
    assert ran == ["a"] and "b" not in results
    assert any("not run: the service cancelled it" in line for line in logs)


def test_a_noise_does_not_throw_away_a_wanted_step():
    ran, results, _logs = conversation(heard("hmm"), {"serverContent": {"interrupted": True}})
    assert ran == ["a", "b"] and results["b"].startswith("ok")


def test_the_same_call_never_runs_twice():
    ran, _results, logs = conversation({"toolCall": {"functionCalls": [call("a"), call("c")]}}, calls=("a", "b"))
    assert ran == ["a", "b", "c"] and any("the same call came twice" in line for line in logs)


@pytest.mark.parametrize("words", [["vazgeç"], ["iptal", " et, Alice"], ["Dur"]])
def test_after_stop_no_waiting_call_runs(words):
    ran, results, _logs = conversation(*map(heard, words))
    assert ran == ["a"] and "the user stopped ALICE" in results["a"]  # the one that was running ends too
    assert results.get("b", "NOT DONE: the user said stop").startswith("NOT DONE: the user said stop")  # "dur" also hangs up


@pytest.mark.parametrize("words", [["iptal", " edilen uçuşu bul"], ["durdurulan videoyu aç"]])
def test_a_sentence_that_only_begins_like_stop_is_not_one(words):
    ran, results, _logs = conversation(*map(heard, words))
    assert ran == ["a", "b"] and results["b"].startswith("ok")


def test_what_is_asked_for_after_a_stop_runs():
    ran, _results, _logs = conversation(heard("dur"), {"serverContent": {"turnComplete": True}}, heard("Spotify'ı aç"))
    assert ran == ["a"]
    ws = WS()
    s, _ = session(ws, agent_ns(interjection=Interjection(list)))
    s._stopped_at = 2
    assert s._unwanted(ws, {**call("x"), "_n": 2}) and not s._unwanted(ws, {**call("y"), "_n": 3})
