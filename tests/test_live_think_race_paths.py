"""Gemini Live's think tool: the brain's answer must not be lost when the timeout answer goes out at the same time."""

from __future__ import annotations

import threading

from alice.voice.live import LiveSession
from tests.test_live_paths import Sent, session


def _captured(monkeypatch, s, ws, question="neden?"):
    """Start a think call but keep its worker from running: return the worker's arguments."""
    got = {}
    ready = threading.Event()

    def capture(*args):
        got["args"] = args
        ready.set()

    monkeypatch.setattr(s, "_think_thread", capture)
    s._run_think(ws, {"id": "7", "name": "think", "args": {"question": question}})
    assert ready.wait(5), "think worker did not start"
    args = got["args"]
    args[6].cancel()  # the timer: the test fires the timeout answer itself
    return args


def test_respond_answers_once(monkeypatch):
    s, _logs = session()
    ws = Sent()
    respond = _captured(monkeypatch, s, ws)[3]
    assert respond("first") is True and respond("second") is False
    assert ws.results() == ["first"]


def test_an_answer_that_loses_the_race_with_the_timeout_still_goes_out(monkeypatch):
    s, logs = session()
    ws = Sent()
    _ws, question, context, respond, answered, lock, timer, t0, release = _captured(monkeypatch, s, ws)
    s.think_answer = lambda q, c="": "kırk iki"

    def racing(text):
        respond("Thinking is taking long")  # the timer fired after the worker checked, before it answered
        return respond(text)

    LiveSession._think_thread(s, ws, question, context, racing, answered, lock, timer, t0, release)
    assert ws.results() == ["Thinking is taking long"]
    late = [m for m in ws.msgs if "clientContent" in m]
    # The answer used to be dropped here: respond refused it and the worker returned.
    assert len(late) == 1
    text = late[0]["clientContent"]["turns"][0]["parts"][0]["text"]
    assert text.startswith("[think finished, tell the user the answer] Answer") and "kırk iki" in text
    assert s._bg == 0 and s._thinking == 0
