"""Six Clocks structured telemetry (issue #1353): one JSONL row per task, from request to verified end.

The model, the screen and the mouse are fakes; no real window, browser or voice service is touched.
"""

from __future__ import annotations

import json
import sys
import time

import pytest

from alice.decider import Answer, Decision, _validate
from alice.reflex.agent import ScreenAgent
from alice.reflex.perceive import Item, Screen
from alice.telemetry.clocks import (TERMINAL_STATUSES, SixClocksTracker, current_tracker, load_traces,
                                    normalize_status, reset_warm_state, traced_tool, tracing, usd_for_tokens)


# ----------------------------------------------------------------------------------------------- helpers
def monotonic_chain(row: dict) -> list[float]:
    """The timestamps that exist in a row, in Six Clocks order."""
    return [row[k] for k in ("t_request", "t_feedback", "t_first_intent", "t_first_action", "t_verified_done",
                             "t_total") if row.get(k) is not None]


def assert_ordered(row: dict) -> None:
    chain = monotonic_chain(row)
    assert chain == sorted(chain), chain


def button(key, label, rect, **kw):
    return Item(key, "ax", kw.pop("role", "Button"), label, rect, ref=int(key[1:]), **kw)


class Obs:
    """A fake window: fixed pages, actions recorded. No image, so the decision never asks for one."""

    def __init__(self, pages, page, moves=None):
        self.pages, self.page, self.moves = pages, page, dict(moves or {})
        self.acts: list[tuple] = []

    def screen(self, goal=""):
        return Screen(self.page, "desktop", list(self.pages[self.page]))

    def act(self, action, item=None, text="", keys="", drop=None):
        self.acts.append((action, item.label if item else None, text, keys))
        nxt = self.moves.get((action, item.label if item else None))
        if nxt:
            self.page = nxt

    def click_at(self, fx, fy):
        self.acts.append(("click_at", fx, fy))

    def drag_at(self, fx, fy, tx, ty):
        self.acts.append(("drag_at", fx, fy, tx, ty))


class Script:
    """A fake decision engine (Jev): each step is a dict of answers; anything left out gets a quiet default."""

    def __init__(self, *steps, engine="jev-3", images=False):
        self.steps, self.engine, self.supports_images, self.calls = list(steps), engine, images, []

    def decide(self, state, questions, images=None):
        _validate(questions)
        self.calls.append(state)
        s = self.steps.pop(0)
        if isinstance(s, BaseException):
            raise s
        first = {q: next(iter(c.criteria)) for q, c in questions.items()
                 if hasattr(c, "criteria") and q in ("item", "drop", "field")}
        defaults = {"action": ("choice", "click"), "done": ("noul", 0.05), "missing": ("noul", 0.05),
                    "key": ("choice", "enter"), "item": ("choice", first.get("item")),
                    "drop": ("choice", first.get("drop")), "field": ("choice", first.get("field")),
                    "target_visible": ("noul", 0.95), "target": ("box", {}), "drag_visible": ("noul", 0.95),
                    "drag_source": ("box", {}), "drop_place": ("box", {}), "draw_area": ("box", {}),
                    "changed_as_asked": ("noul", 0.0)}
        ans = {}
        for q in questions:
            kind, value = defaults[q]
            ans[q] = Answer(kind, s.get(q, value), s.get("conf", 0.9) if q == "action" else 0.9)
        return Decision(ans, self.engine, 0.01)


PANEL = {
    "main": [button("i1", "Kaydet", (0.1, 0.9, 0.2, 0.95)), button("i2", "Ayarlar", (0.3, 0.9, 0.4, 0.95)),
             button("i3", "Gönder", (0.8, 0.9, 0.9, 0.95))],
    "settings": [Item("i1", "ax", "Text", "Ayarlar açık", (0.1, 0.1, 0.5, 0.2))],
}


# ----------------------------------------------------------------------------------------------- tracker
def test_tracker_lifecycle_writes_one_monotonic_jsonl_row(tmp_path):
    trace_dir = tmp_path / "traces"
    tracker = SixClocksTracker(task_type="reflex", goal="test goal", trace_dir=trace_dir, cold_start=True)

    assert tracker.clocks.cold_start is True
    assert tracker.clocks.task_type == "reflex"
    assert tracker.clocks.goal == "test goal"

    tracker.mark_feedback()
    tracker.mark_intent(tier="s1")
    tracker.mark_first_action()
    tracker.mark_verified_done()

    data = tracker.finalize(status="done", token_est=150, usd_est=0.002)

    # "done" is a caller status: the row keeps the five terminal states only
    assert data["status"] == "verified"
    assert data["status"] in TERMINAL_STATUSES
    assert data["token_est"] == 150
    assert data["usd_est"] == 0.002
    assert data["cold_start"] is True
    assert data["s1_calls"] == 1
    assert data["s2_calls"] == 0
    assert data["llm_calls"] == 1
    assert data["trace"] == "six_clocks" and data["v"] == 1
    assert data["duration_ms"] >= 0

    for key in ("t_request", "t_feedback", "t_first_intent", "t_first_action", "t_verified_done", "t_total"):
        assert isinstance(data[key], float), key
    assert_ordered(data)

    jsonl_path = trace_dir / "six_clocks.jsonl"
    assert jsonl_path.exists()
    lines = jsonl_path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    loaded = json.loads(lines[0])
    assert loaded["goal"] == "test goal"
    assert loaded["status"] == "verified"
    assert loaded == data
    assert load_traces(trace_dir) == [data]
    assert load_traces(trace_dir, task_type="reflex") == [data]
    assert load_traces(trace_dir, task_type="voice") == []

    # one task = one row: a second finalize returns the same row and writes nothing
    again = tracker.finalize(status="failed", error="late")
    assert again is data
    assert tracker.finalized is True
    assert len(jsonl_path.read_text(encoding="utf-8").splitlines()) == 1


def test_instant_command_has_no_model_calls_and_no_intent(tmp_path):
    trace_dir = tmp_path / "traces"
    tracker = SixClocksTracker(task_type="desktop", goal="scroll down", trace_dir=trace_dir, cold_start=False)
    tracker.mark_feedback()
    tracker.mark_first_action()
    tracker.mark_verified_done()
    data = tracker.finalize(status="done", token_est=0, usd_est=0.0)

    assert data["llm_calls"] == 0
    assert data["s1_calls"] == 0
    assert data["s2_calls"] == 0
    assert data["cold_start"] is False
    assert data["t_first_intent"] is None  # nothing was decided by a model
    assert data["t_feedback"] is not None and data["t_first_action"] is not None
    assert_ordered(data)


def test_s1_and_s2_calls_are_counted_separately_with_tokens(tmp_path):
    tracker = SixClocksTracker("reflex", "split", trace_dir=tmp_path / "t", cold_start=True)
    tracker.mark_intent(tier="s1")
    first = tracker.clocks.t_first_intent
    tracker.mark_intent(tier="s1")
    tracker.mark_intent(tier="s2", tokens=1000)
    tracker.mark_intent(tier="s2", tokens=500)
    row = tracker.finalize(status="verified")

    # the first intent wins: later calls keep the first timestamp
    assert row["t_first_intent"] == pytest.approx(first, abs=1e-5)
    assert row["s1_calls"] == 2
    assert row["s2_calls"] == 2
    assert row["llm_calls"] == 4
    assert row["token_est"] == 1500
    assert row["usd_est"] == pytest.approx(usd_for_tokens(1500), abs=1e-6)
    assert_ordered(row)


def test_never_reached_stages_stay_null(tmp_path):
    tracker = SixClocksTracker("reflex", "stopped before acting", trace_dir=tmp_path / "t")
    tracker.mark_feedback()
    tracker.mark_intent()  # a deterministic route, no model call
    row = tracker.finalize(status="stopped", error="the user stopped it")

    assert row["status"] == "stopped"
    assert row["error"] == "the user stopped it"
    assert row["llm_calls"] == 0
    assert row["t_first_intent"] is not None
    assert row["t_first_action"] is None and row["t_verified_done"] is None
    assert row["t_total"] is not None
    assert_ordered(row)


def test_finalize_normalizes_caller_statuses(tmp_path):
    cases = {"done": "verified", "clicked": "verified", "steps_done": "verified", "likely_done": "unverified",
             "acted": "unverified", "error": "failed", "needs_help": "failed", "max_steps": "failed",
             "needs_login": "needs_confirmation", "aborted": "stopped", "durduruldu": "stopped",
             "completed": "verified", "something odd": "unverified"}
    for raw, expected in cases.items():
        assert normalize_status(raw) == expected
        assert normalize_status(raw) in TERMINAL_STATUSES
        row = SixClocksTracker("reflex", raw, trace_dir=tmp_path / "t", measure_resources=False,
                               cold_start=True).finalize(status=raw)
        assert row["status"] == expected, raw
    assert len(load_traces(tmp_path / "t")) == len(cases)


def test_fail_records_the_error_and_status(tmp_path):
    tracker = SixClocksTracker("reflex", "boom", trace_dir=tmp_path / "t", cold_start=True)
    row = tracker.fail(RuntimeError("uia timeout\n  at line 4"))
    assert row["status"] == "failed"
    assert row["error"] == "uia timeout at line 4"  # whitespace collapsed to one line
    assert row["t_verified_done"] is None
    assert tracker.finalized


def test_cold_start_is_the_first_task_of_its_type(tmp_path):
    # clear every type: an earlier test module may already have run a "browser" (or other) task in this process
    reset_warm_state()
    try:
        a = SixClocksTracker("reflex", "one", trace_dir=tmp_path / "t", measure_resources=False)
        b = SixClocksTracker("reflex", "two", trace_dir=tmp_path / "t", measure_resources=False)
        c = SixClocksTracker("browser", "three", trace_dir=tmp_path / "t", measure_resources=False)
        assert a.clocks.cold_start is True
        assert b.clocks.cold_start is False
        assert c.clocks.cold_start is True
        assert SixClocksTracker("reflex", "explicit", cold_start=True).clocks.cold_start is True
        reset_warm_state()
        assert SixClocksTracker("reflex", "again").clocks.cold_start is True
    finally:
        reset_warm_state()  # leave no warm state behind for the tests that run after this one


def test_steps_are_recorded_bounded_and_counted(tmp_path):
    tracker = SixClocksTracker("reflex", "steps", trace_dir=tmp_path / "t", cold_start=True, measure_resources=False)
    tracker.add_step(1, ms=12.34, action="click", done=0.91, item="Kaydet")
    tracker.add_step(2, ms=5.0, action="press_key", extra="")
    row = tracker.finalize(status="verified")

    assert row["step_count"] == 2
    assert row["steps"][0]["step"] == 1
    assert row["steps"][0]["ms"] == 12.3
    assert row["steps"][0]["action"] == "click"
    assert row["steps"][0]["n"] == 1
    assert "extra" not in row["steps"][1]  # empty fields are dropped
    assert tracker.steps == row["steps"]
    # every row carries an increasing step counter; the in-memory list stays bounded
    for n in range(3, 260):
        tracker.add_step(n, ms=1.0)
    assert len(tracker.steps) <= 200
    tracker.set_meta(window="Panel", mode="fast")
    last = SixClocksTracker("reflex", "meta", trace_dir=tmp_path / "t", measure_resources=False, cold_start=True)
    last.set_meta(window="Panel")
    assert last.finalize(status="verified", meta={"mode": "fast"})["meta"] == {"window": "Panel", "mode": "fast"}


def test_serialisation_overhead_is_under_two_ms(tmp_path):
    """The best of five: what it costs, not what else a busy machine did meanwhile (one append took 153 ms once)."""
    rounds, step_ms, end_ms = 50, [], []
    for n in range(5):
        tracker = SixClocksTracker("reflex", f"overhead{n}", trace_dir=tmp_path / "t", cold_start=True,
                                   measure_resources=False)
        t0 = time.perf_counter()
        for i in range(rounds):
            tracker.add_step(i, ms=1.5, action="click", done=0.5)
        t1 = time.perf_counter()
        json.dumps(tracker.finalize(status="verified"))  # includes the JSONL append
        step_ms.append((t1 - t0) / rounds * 1000)
        end_ms.append((time.perf_counter() - t1) * 1000)

    assert min(step_ms) < 2.0, f"add_step took {min(step_ms):.3f} ms"
    assert min(end_ms) < 100.0
    path = tmp_path / "t" / "six_clocks.jsonl"
    assert len(path.read_text(encoding="utf-8").splitlines()) == 5


def test_out_of_order_stages_are_raised_to_keep_the_chain_monotonic():
    tracker = SixClocksTracker("reflex", "order", trace_dir=None, cold_start=True, measure_resources=False,
                               t_request=100.0)
    tracker.mark_verified_done(t=101.0)
    tracker.mark_feedback(t=105.0)  # a late feedback reading
    tracker.mark_first_action(t=99.0)  # an early caller value
    row = tracker.finalize(status="verified", t_total=106.0)
    assert_ordered(row)
    assert row["t_request"] == 100.0
    assert row["t_feedback"] == 105.0


def test_tracing_context_manages_current_tracker_and_status(tmp_path):
    with tracing("browser", "browser click", trace_dir=tmp_path / "t", cold_start=True,
                 measure_resources=False) as clocks:
        assert current_tracker() is clocks
        clocks.mark_feedback()
        clocks.mark_intent()
        clocks.mark_first_action()
    assert current_tracker() is None
    row = load_traces(tmp_path / "t", task_type="browser")[-1]
    assert row["status"] == "unverified"  # the block ended without a verified read-back
    assert row["goal"] == "browser click"
    assert_ordered(row)

    with pytest.raises(RuntimeError):
        with tracing("browser", "browser type", trace_dir=tmp_path / "t", cold_start=True,
                     measure_resources=False):
            raise RuntimeError("user stopped the browser")
    row = load_traces(tmp_path / "t", task_type="browser")[-1]
    assert row["status"] == "stopped"
    assert "RuntimeError" in row["error"]

    with tracing("browser", "browser open", trace_dir=tmp_path / "t", cold_start=True,
                 measure_resources=False) as clocks:
        clocks.finalize(status="verified")
    assert load_traces(tmp_path / "t", task_type="browser")[-1]["status"] == "verified"


def test_traced_tool_records_verified_and_failed_calls(tmp_path, monkeypatch):
    monkeypatch.setenv("ALICE_TRACE_DIR", str(tmp_path / "t"))

    class Tool:
        name = "windows"

        @traced_tool("desktop")
        def run(self, action, **kw):
            if action == "boom":
                raise RuntimeError("uia failed")
            if action == "soft":
                return type("R", (), {"is_error": True, "text": "not found", "ok": False})()
            return type("R", (), {"is_error": False, "text": "done", "ok": True})()

    tool = Tool()
    assert tool.run("scroll").ok
    assert tool.run("soft").ok is False
    with pytest.raises(RuntimeError):
        tool.run("boom")

    rows = load_traces(tmp_path / "t", task_type="desktop")
    assert [r["status"] for r in rows] == ["verified", "failed", "failed"]
    assert rows[0]["goal"] == "windows scroll"
    assert rows[0]["llm_calls"] == 0  # a deterministic tool call
    assert rows[0]["t_verified_done"] is not None
    assert rows[1]["t_verified_done"] is None and "not found" in rows[1]["error"]
    assert rows[2]["t_verified_done"] is None and "RuntimeError" in rows[2]["error"]
    for r in rows:
        assert r["duration_ms"] >= 0
        assert_ordered(r)


def test_default_trace_dir_honours_the_environment(tmp_path, monkeypatch):
    from alice.telemetry.clocks import default_trace_dir

    monkeypatch.setenv("ALICE_TRACE_DIR", str(tmp_path / "env-traces"))
    assert default_trace_dir() == tmp_path / "env-traces"
    tracker = SixClocksTracker("voice", "voice turn", measure_resources=False, cold_start=True)
    row = tracker.finalize(status="unverified")
    assert (tmp_path / "env-traces" / "six_clocks.jsonl").exists()
    assert load_traces()[0]["trace"] == row["trace"]


# ----------------------------------------------------------------------------------------------- reflex
def test_mocked_three_step_reflex_task(tmp_path):
    """A 3-step Reflex task with a fake Jev: three decisions, two clicks, the third step confirms the goal."""
    trace_dir = tmp_path / "traces"
    obs = Obs(PANEL, "main")
    decider = Script({"action": "click", "item": "i1", "done": 0.05},
                     {"action": "click", "item": "i2", "done": 0.05},
                     {"action": "click", "done": 0.95})
    agent = ScreenAgent(obs, decider, settle=0)
    agent.trace_dir = trace_dir

    res = agent.run("kaydet ve gönder")
    assert res.status == "unverified"  # fake window never changes after either click
    assert len(decider.calls) == 3

    rows = load_traces(trace_dir, task_type="reflex")
    assert len(rows) == 1
    row = rows[0]
    assert row["status"] == "unverified"
    assert row["goal"] == "kaydet ve gönder"
    assert row["s1_calls"] == 3  # Jev = System One
    assert row["s2_calls"] == 0
    assert row["llm_calls"] == 3
    assert row["step_count"] == 3
    assert [s["step"] for s in row["steps"]] == [1, 2, 3]
    assert [s["action"] for s in row["steps"]] == ["click", "click", "click"]
    assert row["steps"][2]["done"] == 0.95
    assert row["meta"]["result"] == "unverified"
    # the third decision said done, but the two dispatched actions were not confirmed
    assert res.steps == 2 and row["meta"]["steps"] == 2
    for key in ("t_feedback", "t_first_intent", "t_first_action"):
        assert row[key] is not None, key
    assert row["t_verified_done"] is None
    assert_ordered(row)
    assert row["duration_ms"] >= 0


def test_reflex_failure_is_traced_as_failed(tmp_path):
    from alice.decider import DeciderError

    trace_dir = tmp_path / "traces"
    agent = ScreenAgent(Obs(PANEL, "main"), Script(DeciderError("jev down")), settle=0)
    agent.trace_dir = trace_dir
    res = agent.run("bir şey yap")
    assert res.status == "error"

    row = load_traces(trace_dir, task_type="reflex")[-1]
    assert row["status"] == "failed"
    assert "decision engine error" in row["error"]
    assert row["t_first_action"] is None
    assert row["t_verified_done"] is None
    assert row["meta"]["result"] == "error"
    assert_ordered(row)


def test_reflex_typing_a_given_text_is_a_deterministic_route(tmp_path):
    """Press first + type: the route is chosen in code (no model call at all) and the input is dispatched."""
    trace_dir = tmp_path / "traces"
    obs = Obs(PANEL, "main")
    decider = Script({"done": 0.95})
    agent = ScreenAgent(obs, decider, settle=0)
    agent.trace_dir = trace_dir
    res = agent.run("hesapla", text="2^20=", press_first=["escape"])
    assert res.status == "unverified"  # fake observer does not confirm the typed text

    row = load_traces(trace_dir, task_type="reflex")[-1]
    assert row["status"] == "unverified"
    assert row["t_verified_done"] is None
    assert row["llm_calls"] == 1  # only the second (done) decision called Jev; the typing was deterministic
    assert row["s1_calls"] == 1
    assert row["t_first_action"] is not None
    assert_ordered(row)
    assert ("type_keys", None, "2^20=", "") in obs.acts


def test_exception_status_needs_an_explicit_user_stop():
    from alice.telemetry.clocks import exception_status

    assert exception_status(RuntimeError("user stopped the browser")) == "stopped"
    assert exception_status(RuntimeError("durduruldu")) == "stopped"
    assert exception_status(KeyboardInterrupt()) == "stopped"
    # infrastructure errors that merely contain a stop-like word are failures, not user aborts
    assert exception_status(RuntimeError("request cancelled by server")) == "failed"
    assert exception_status(RuntimeError("connection interrupted")) == "failed"
    assert exception_status(TimeoutError("timed out")) == "failed"


def test_estimate_messages_tokens_fallback_counts_image_parts(monkeypatch):
    from alice.telemetry.clocks import IMAGE_PART_TOKENS, estimate_messages_tokens

    monkeypatch.setitem(sys.modules, "alice.providers.router", None)  # force the fallback estimator
    messages = [
        {"role": "user", "content": "hello world " * 35},
        {"role": "user", "content": [{"type": "text", "text": "look at this " * 35},
                                      {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}]},
    ]
    tokens = estimate_messages_tokens(messages)
    assert tokens >= IMAGE_PART_TOKENS
    assert tokens == pytest.approx(250 + 1100, abs=15)


def test_trace_file_is_pruned_to_its_newer_half(tmp_path, monkeypatch):
    from alice.telemetry import clocks as clocks_mod

    monkeypatch.setattr(clocks_mod, "TRACE_MAX", 1500)
    trace_dir = tmp_path / "traces"
    for n in range(12):
        SixClocksTracker("reflex", f"task {n}", trace_dir=trace_dir, cold_start=True,
                         measure_resources=False).finalize(status="verified", meta={"pad": "x" * 300})
    rows = load_traces(trace_dir)
    assert 0 < len(rows) < 12
    assert rows[-1]["goal"] == "task 11"  # the newest row survives the prune
    assert [int(r["goal"].split()[-1]) for r in rows] == sorted(int(r["goal"].split()[-1]) for r in rows)
    assert not list(trace_dir.glob("*.tmp"))  # no temp file left behind


def test_resource_sampling_with_wait_still_returns_numbers():
    from alice.telemetry.clocks import sample_resources, tree_pids

    assert isinstance(tree_pids(wait=True), tuple)
    cpu, rss, vram = sample_resources(wait=True)
    assert cpu >= 0.0 and rss > 0.0 and vram >= 0.0


def test_each_reflex_task_is_its_own_row(tmp_path):
    reset_warm_state("reflex")
    trace_dir = tmp_path / "traces"
    for n in range(2):
        agent = ScreenAgent(Obs(PANEL, "main"), Script({"done": 0.95}), settle=0)
        agent.trace_dir = trace_dir
        agent.run(f"iş {n}")
    rows = load_traces(trace_dir, task_type="reflex")
    assert len(rows) == 2
    assert [r["goal"] for r in rows] == ["iş 0", "iş 1"]
    assert [r["cold_start"] for r in rows] == [True, False]  # first task of a type is the cold one
