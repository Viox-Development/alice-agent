"""One record per ALICE Live request, from the last word to the answer (#1584)."""

from __future__ import annotations

import base64
import re
import time
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from alice import session as sess
from alice.app.server import AppServer, AppState
from alice.config import alice_home
from alice.telemetry import request
from alice.telemetry.request import RequestClock
from alice.tools.base import READ, ToolResult
from alice.voice import latency
from tests.conftest import FakeProvider, make_config

JS = (Path(__file__).resolve().parents[1] / "alice" / "app" / "static" / "live.js").read_text(encoding="utf-8")


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


def test_marks_count_from_the_last_word_and_only_once():
    t = Clock()
    c = RequestClock({"via": "stt", "since_ms": 900, "upload_ms": 200, "stt_ms": 650}, clock=t)
    t.now += 0.1
    c.mark("model")
    t.now += 0.5
    c.mark("token")
    c.mark("model")  # the second model call is not the first one
    c.took("route", 0.03)
    c.took("route", 0.02)
    c.note("model", "a b:m")
    row = c.finish("done")
    assert row == {"id": c.id, "via": "stt", "end": "done", "model": "a_b:m", "received_at": 900, "upload_ms": 200,
                   "stt_ms": 650, "route_ms": 50, "model_at": 1000, "token_at": 1500, "end_at": 1500}
    c.mark("words")
    assert c.finish() == {}  # one record, whatever comes later


def test_the_time_from_looking_to_acting():
    t = Clock()
    c = RequestClock(clock=t)
    for look, act in ((0.2, 0.4), (0.1, 1.0)):
        t.now += look
        c.saw()
        t.now += act
        c.acted()
    c.acted()  # no new look before it: not a measurement of its own
    c.saw()
    c.asked()
    t.now += 60  # the user thinks about a question
    c.acted()
    row = c.finish("done")
    assert row["see_act_ms"] == 700 and row["inputs"] == 4 and row["input_at"] == 600


@pytest.mark.parametrize("bad", [None, "soon", True, -5, float("nan"), float("inf"), [], 10**400])
def test_what_the_page_sends_is_checked(bad):
    c = RequestClock({"via": "<script>", "since_ms": bad, "stt_ms": bad, "words": "secret"})
    row = c.finish()
    assert row["via"] == "typed" and set(row) == {"id", "via", "end", "end_at"} and row["end_at"] < 1000


def test_nothing_outside_live_is_timed():
    ctx = SimpleNamespace(state={})
    request.saw(ctx)
    request.acted(ctx)
    request.acting(ctx)
    assert request.of(ctx) is None and request.of(None) is None and ctx.state == {}


def test_guide_and_preview_send_no_input():
    c = RequestClock()
    ctx = SimpleNamespace(state={request.STATE_KEY: c, "execution_mode": "guide"}, config=None)
    request.acting(ctx)
    assert "input_at" not in c.values
    ctx.state["execution_mode"] = "background"
    request.acting(ctx)
    assert "input_at" in c.values


# ---------------------------------------------------------------------------------------------------- through the app
def _log() -> list[str]:
    path = alice_home() / "logs" / "voice-timing.log"
    return path.read_text(encoding="utf-8").splitlines() if path.exists() else []


def _wait(n: int) -> list[str]:
    end = time.monotonic() + 15
    while time.monotonic() < end and len(_log()) < n:
        time.sleep(0.02)
    return _log()


@pytest.fixture
def app(workdir):
    script: list = []
    c = make_config({"brain": ["a:m"], "fast": ["a:m"]}, quick_replies=False, suggestions=False)
    state = AppState(c, workdir, "auto", provider_factory=lambda pc: FakeProvider("a", script))
    srv = AppServer(state).start()
    client = httpx.Client(base_url=srv.url.split("/?")[0], headers={"X-Alice-Token": state.token}, timeout=10)
    yield state, client, script
    srv.stop()


def test_a_typed_request_is_one_line_without_the_words(app):
    state, client, script = app
    script.append("The secret is pudding.")
    assert client.post("/api/send", json={"text": "what is the diary about", "sid": sess.LIVE_SID}).json()["ok"]
    line = _wait(1)[-1]
    assert re.search(r" source=live id=[0-9a-f]{8} via=typed end=done model=a:m ", line)
    at = {k: int(v) for k, v in re.findall(r"(\w+_at)=(\d+)", line)}
    assert at["model_at"] <= at["token_at"] <= at["end_at"] and "words_at" in at and "calls=1" in line
    assert not any(k in line for k in ("received_at", "stt_ms", "route_ms", "tool_at", "input_at", "secret", "diary", "pudding"))
    assert request.STATE_KEY not in state.live_chat().ctx.state
    end = time.monotonic() + 15  # its row is written right after its line
    while time.monotonic() < end and not latency.load():
        time.sleep(0.02)
    assert latency.load()[-1]["via"] == "typed"


def test_a_transcribed_request_keeps_what_came_before(app, monkeypatch):
    state, client, script = app
    monkeypatch.setattr(state, "transcribe", lambda data, name: "hello")
    r = client.post("/api/transcribe", json={"audio": base64.b64encode(b"x" * 3000).decode(), "source": "live",
                                             "tail_ms": 300}).json()
    assert r["text"] == "hello" and _log() == []  # the request's own line has these
    script.append("Hi!")
    client.post("/api/send", json={"text": "hello", "sid": sess.LIVE_SID,
                                   "timing": {"via": "stt", "since_ms": 1200, "upload_ms": 300, "stt_ms": 850}})
    line = _wait(1)[-1]
    assert "via=stt" in line and "received_at=1200 upload_ms=300 stt_ms=850" in line
    assert int(re.search(r"words_at=(\d+)", line)[1]) >= 1200


def test_a_recording_without_words_is_still_logged(app, monkeypatch):
    state, client, _script = app
    monkeypatch.setattr(state, "transcribe", lambda data, name: " ")
    client.post("/api/transcribe", json={"audio": base64.b64encode(b"x" * 3000).decode(), "source": "live", "tail_ms": 300})
    assert "source=live tail_ms=300 stt_ms=" in _log()[-1]


def test_a_tool_step_is_timed_and_other_chats_are_not(app):
    state, client, script = app
    name = "system_info"
    state.live_chat().agent.tools[name].run = lambda ctx, **kw: ToolResult("ok")
    state.live_chat().agent.tools[name].risk_for = lambda args: READ
    script += [{"content": "", "tool_calls": [{"id": "1", "type": "function",
                                               "function": {"name": name, "arguments": "{}"}}]}, "Done."]
    client.post("/api/send", json={"text": "start", "sid": sess.LIVE_SID})
    line = _wait(1)[-1]
    assert "tool_at=" in line and "calls=2" in line
    script.append("Hello.")
    client.post("/api/send", json={"text": "hi", "timing": {"via": "voice"}})
    end = time.monotonic() + 10
    while time.monotonic() < end and (state.chat.busy or script):
        time.sleep(0.02)
    assert len(_log()) == 1


def test_the_bar_sends_how_it_was_said():
    assert '{ via: "voice", last, decided_ms: got.decided_ms, ready_ms: got.ready_ms }' in JS
    assert '{ via: "stt", last, upload_ms: tail, stt_ms: r.stt_ms }' in JS
    assert "timing.since_ms = Math.round(performance.now() - last)" in JS and "/api/live/timing" not in JS


# ---------------------------------------------------------------------------------------------------- the summary
def test_the_summary_says_where_the_time_goes():
    assert latency.live_summary() == ""
    latency.record("bar", 0.9)  # a row from before the records: it has no steps to show
    assert latency.live_summary() == ""
    for n in range(1, 4):
        request.write({"id": f"0000000{n}", "via": "stt" if n < 3 else "typed", "end": "done", "stt_ms": 600 * n,
                       "model_at": 700, "token_at": 700 + 1000 * n, "input_at": 3000, "words_at": 2000 * n, "end_at": 9000})
    text = latency.live_summary()
    assert "Live bar: 3 requests (2 stt, 1 typed)" in text
    assert "speech to text: median 1.20 s" in text and "model's first data: median 2.00 s, slowest 10% above 2.80 s (3)" in text
    assert "first words: median 4.00 s" in text and "whole request: median 9.00 s" in text
    assert "last word to the upload" not in text  # it never happened
    assert "bar: 4 turns, median 3.0 s" in latency.summary()


def test_the_summary_sets_a_ready_connection_against_a_new_one():
    for warm, wait in ((1, 300), (0, 500)):
        request.write({"id": "a", "via": "voice", "end": "done", "model_at": 100, "token_at": 100 + wait, "words_at": 900,
                       **({"warm": 1} if warm else {})})
    text = latency.live_summary()
    assert "connection ready: median 0.30 s" in text and "connection not ready: median 0.50 s" in text


def test_a_request_stopped_before_anything_showed_is_logged_but_not_a_wait():
    request.write({"id": "a", "via": "typed", "end": "stopped", "end_at": 400})
    assert "end=stopped" in _log()[-1] and latency.load() == []


def test_something_that_happened_at_once_is_still_in_the_record(monkeypatch, tmp_path):
    monkeypatch.setattr(latency, "log_path", lambda: tmp_path / "latency.jsonl")
    latency.record("bar", 0.0, input_at=0, model_at=None, tools=False)
    row = latency.load()[-1]
    assert row["input_at"] == 0 and "model_at" not in row and "tools" not in row
