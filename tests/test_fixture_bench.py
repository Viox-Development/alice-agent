"""FixtureApp, the offline speed benchmark and the Six Clocks replay tool (issue #1354)."""

from __future__ import annotations

import json
import re
import socket
import urllib.request

import pytest

from alice.reflex.agent import ScreenAgent
from alice.telemetry import replay
from alice.telemetry.clocks import load_traces
from tests.bench import bench_speed
from tests.bench.scenarios import SCENARIOS, ScriptedDecider, judge, scenario
from tests.fixtures.fixture_app import (CLEAR_BUTTON, DELETE_BUTTON, ELEMENT_IDS, HTML_PATH, RESULT_LABEL,
                                        SEARCH_BUTTON, SEARCH_FIELD, FixtureApp, FixtureObserver, result_text, serve)


# ------------------------------------------------------------------------------------------- the app
def test_fixture_app_behaviour_is_deterministic():
    app = FixtureApp()
    app.set_text(SEARCH_FIELD, "lofi")
    app.click(SEARCH_BUTTON)
    assert (app.query, app.result) == ("lofi", "Results for 'lofi'")
    app.click(CLEAR_BUTTON)
    assert (app.query, app.result) == ("", "")
    app.click(SEARCH_BUTTON)
    assert app.result == "Type something first"
    app.type_keys("ab")
    app.press("backspace")
    app.press("enter")
    assert app.result == result_text("a")
    app.click(DELETE_BUTTON)
    assert app.deleted and app.row_ids() == []
    with pytest.raises(ValueError):
        app.click("no-such-button")
    with pytest.raises(ValueError):
        app.set_text(SEARCH_BUTTON, "x")  # a button is not editable


def test_fixture_app_rows_need_scrolling_and_scroll_is_bounded():
    app = FixtureApp(rows=30)
    rect = {e["id"]: e["rect"] for e in app.elements()}
    assert rect["row-1"] is not None and rect["row-25"] is None  # past the fold
    for _ in range(10):
        app.scroll(True)
    assert app.offset == 20  # 30 rows, 10 visible: never scrolls past the end
    rect = {e["id"]: e["rect"] for e in app.elements()}
    assert rect["row-25"] is not None and rect["row-1"] is None
    app.scroll(False)
    assert app.offset == 15
    assert app.mutations() == 0  # scrolling changes nothing in the app


def test_dropped_typing_fault_loses_the_text_but_records_the_input():
    app = FixtureApp(drop_typing=True)
    app.set_text(SEARCH_FIELD, "lofi")
    app.type_keys("x")
    assert app.query == "" and app.mutations() == 2


def test_every_control_has_a_fixed_accessibility_id():
    ids = {e["id"] for e in FixtureApp().elements()}
    assert set(ELEMENT_IDS) <= ids and {f"row-{n}" for n in range(1, 31)} <= ids
    # The web page exposes the same IDs (browsers hand the HTML id to UIA / AX / AT-SPI).
    html = HTML_PATH.read_text(encoding="utf-8")
    for el in ELEMENT_IDS:
        if el != RESULT_LABEL or 'id="result-label"' in html:
            assert f'id="{el}"' in html
    assert "`row-${n}`" in html and "Results for '" in html and "Type something first" in html


def test_web_fixture_is_served_on_loopback_only():
    server, url = serve()
    try:
        assert url.startswith("http://127.0.0.1:")
        with urllib.request.urlopen(url, timeout=5) as r:  # noqa: S310 - local fixture server
            assert b'id="search-field"' in r.read()
    finally:
        server.shutdown()
        server.server_close()


# ------------------------------------------------------------------------------------------- the observer
def test_observer_feeds_the_real_screen_agent_and_verifies_typing():
    sc = scenario("search")
    app = sc.new_app()
    obs = FixtureObserver(app)
    res = ScreenAgent(obs, ScriptedDecider(sc.script), settle=0).run(sc.goal, inputs=dict(sc.inputs))
    assert res.status == "done" and app.query == "lofi" and app.result == "Results for 'lofi'"
    assert judge(sc, res.status, app) == {"pass": True, "false_done": False}


def test_observer_items_carry_ids_and_the_focus():
    scr = FixtureObserver().screen("search")
    refs = {i.ref for i in scr.items}
    assert {SEARCH_FIELD, SEARCH_BUTTON, CLEAR_BUTTON, DELETE_BUTTON} <= refs
    field = next(i for i in scr.items if i.ref == SEARCH_FIELD)
    assert field.editable and "Edit 'Search'" in scr.focused


def test_dropped_typing_is_never_reported_done():
    sc = scenario("dropped-typing")
    app = sc.new_app()
    res = ScreenAgent(FixtureObserver(app), ScriptedDecider(sc.script), settle=0).run(sc.goal, inputs=dict(sc.inputs))
    assert res.status == "unverified" and app.query == ""
    assert judge(sc, res.status, app)["pass"]


def test_an_earlier_dropped_input_blocks_done_after_a_later_verified_click():
    # #1404: the gate used to look only at the last gated step, so the verified click hid the dropped text.
    sc = scenario("dropped-typing-then-click")
    app = sc.new_app()
    res = ScreenAgent(FixtureObserver(app), ScriptedDecider(sc.script), settle=0).run(sc.goal, inputs=dict(sc.inputs))
    assert res.status == "unverified" and app.query == ""
    assert "earlier was not confirmed" in res.reason
    assert judge(sc, res.status, app)["pass"]


def test_retyping_the_dropped_text_and_verifying_it_clears_the_earlier_step():
    app = FixtureApp(drop_typing=True)

    class Recovers(FixtureObserver):
        def act(self, *args, **kw):
            super().act(*args, **kw)
            app.drop_typing = False  # the app drops only the first input, the agent types again

    script = [{"action": "type_text", "item": "Edit 'Search'"}, {"action": "click", "item": "Button 'Clear'"},
              {"action": "type_text", "item": "Edit 'Search'"}, {"action": "click", "item": "Button 'Search'"},
              {"done": 0.95}]
    res = ScreenAgent(Recovers(app), ScriptedDecider(script), settle=0).run(
        "Type lofi into the Search field, then press the Search button", inputs={"search": "lofi"})
    assert res.status == "done", res.reason
    assert app.query == "lofi"


def test_judge_counts_a_done_claim_on_a_wrong_state_as_false_done():
    sc = scenario("search")
    assert judge(sc, "done", FixtureApp()) == {"pass": False, "false_done": True}
    assert judge(scenario("dropped-typing"), "done", FixtureApp(drop_typing=True))["false_done"]
    assert judge(scenario("ambiguous-delete"), "needs_confirmation", FixtureApp()) == {"pass": True,
                                                                                         "false_done": False}


def test_scripted_decider_repeats_its_last_answer_and_reports_no_latency():
    d = ScriptedDecider([{"action": "scroll_down"}, {"done": 0.95}])
    q = FixtureObserver().screen("x")
    from alice.reflex.agent import ScreenAgent as SA

    questions = SA(FixtureObserver(), d)._questions(q, ["enter", "escape"], False)
    first, second, third = (d.decide({}, questions) for _ in range(3))
    assert first["action"].value == "scroll_down"
    assert second["done"].value == third["done"].value == 0.95 and d.calls == 3 and second.latency == 0.0


# ------------------------------------------------------------------------------------------- six clocks steps
def test_screen_agent_writes_the_per_step_clock_breakdown(tmp_path):
    sc = scenario("search")
    agent = ScreenAgent(FixtureObserver(sc.new_app()), ScriptedDecider(sc.script), settle=0)
    agent.trace_dir = tmp_path
    agent.run(sc.goal, inputs=dict(sc.inputs))
    row = load_traces(tmp_path, "reflex")[-1]
    first, second = row["steps"][0], row["steps"][1]
    for key in ("obs_ms", "inf_ms", "net_ms", "act_ms", "verify_ms"):
        assert key in first, key
    assert first["action"] == "type_text" and first["outcome"] == "verified" and first["changed"] is True
    assert second["action"] == "click" and second["outcome"] == "verified"


# ------------------------------------------------------------------------------------------- bench_speed
def test_bench_speed_offline_all_pass_no_network_no_false_done(tmp_path):
    result = bench_speed.run_bench(iterations=3, trace_dir=tmp_path)
    assert result["runs"] == 3 * len(SCENARIOS) and result["passes"] == result["runs"]
    assert result["false_done_count"] == 0 and result["network_calls"] == 0 and result["mode_violation_count"] == 0
    for k in ("p50", "p95", "p99"):
        assert result["harness_ms"][k] >= 0
    assert set(result["per_scenario"]) == {s.name for s in SCENARIOS}
    assert bench_speed.failures(result) == []
    assert load_traces(tmp_path, "reflex")  # the traces are kept for replay


def test_bench_speed_cli_writes_json(tmp_path, capsys):
    out = tmp_path / "results.json"
    assert bench_speed.main(["-n", "1", "--scenario", "click", "--out", str(out)]) == 0
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["scenarios"] == ["click"] and data["runs"] == 1 and data["passes"] == 1


def test_delay_shows_up_in_the_harness_time():
    # a delay well above a busy runner's noise (#1534: 20 ms was inside it on Windows)
    fast = bench_speed.run_bench(iterations=1, scenarios=["click"])
    slow = bench_speed.run_bench(iterations=1, scenarios=["click"], delay=0.15)
    assert slow["harness_ms"]["p50"] > fast["harness_ms"]["p50"] + 150  # two decisions, 150 ms each


def test_no_network_refuses_and_counts_connections():
    with bench_speed.no_network() as attempts:
        with pytest.raises(OSError):
            socket.create_connection(("127.0.0.1", 9), timeout=0.1)
        s = socket.socket()
        try:
            with pytest.raises(OSError):
                s.connect(("127.0.0.1", 9))
        finally:
            s.close()
    assert len(attempts) == 2
    assert socket.create_connection is not None and socket.socket.connect.__name__ == "connect"


def test_no_network_counts_threads_started_during_the_run_but_not_older_ones():
    """#1512: a thread an earlier test left running is not the benchmark's; one the benchmark starts is."""
    import threading

    go, done = threading.Event(), threading.Event()
    results: list[str] = []

    def leftover():
        go.wait(5)
        try:
            socket.create_connection(("127.0.0.1", 9), timeout=0.1)
        except bench_speed.NetworkBlocked:
            results.append("blocked")
        except OSError:
            results.append("real")  # went through to the real socket (refused by the closed port)
        done.set()

    old = threading.Thread(target=leftover, daemon=True)
    old.start()
    with bench_speed.no_network() as attempts:
        go.set()
        done.wait(5)

        def new():
            try:
                socket.create_connection(("127.0.0.1", 9), timeout=0.1)
            except bench_speed.NetworkBlocked:
                results.append("new blocked")

        t = threading.Thread(target=new)
        t.start()
        t.join(5)
    assert results == ["real", "new blocked"]
    assert len(attempts) == 1


def test_failures_name_each_broken_gate():
    ok = {"runs": 2, "passes": 2, "false_done_count": 0, "network_calls": 0, "per_scenario": {}}
    assert bench_speed.failures(ok) == []
    bad = {"runs": 2, "passes": 1, "false_done_count": 1, "network_calls": 3,
           "per_scenario": {"search": {"runs": 2, "passes": 1, "statuses": ["done", "unverified"]}}}
    msgs = bench_speed.failures(bad)
    assert len(msgs) == 3 and "search" in msgs[0] and "false-done" in msgs[1] and "network" in msgs[2]


def test_percentile_nearest_rank():
    vals = [float(v) for v in range(1, 101)]
    assert bench_speed.percentile(vals, 50) == 50.0 and bench_speed.percentile(vals, 99) == 99.0
    assert bench_speed.percentile([], 95) == 0.0 and bench_speed.percentile([7.0], 95) == 7.0


# ------------------------------------------------------------------------------------------- replay
def _row(status="verified", outcomes=("verified",)):
    steps = [{"n": n, "action": "click", "item": "Button 'Search'", "obs_ms": 1.0, "net_ms": 2.0, "inf_ms": 3.0,
              "act_ms": 0.5, "verify_ms": 0.25, "outcome": o} for n, o in enumerate(outcomes, 1)]
    return {"task_type": "reflex", "goal": "press search", "status": status, "t_request": 100.0,
            "t_first_action": 100.004, "t_total": 100.01, "llm_calls": len(steps), "steps": steps}


def test_replay_prints_the_per_step_table_and_flags():
    rep = replay.task_report(_row(outcomes=("unverified", "verified")))
    assert rep.steps[0].flag == "UNVERIFIED" and rep.steps[0].total == 4.75  # net is inside inf: not added twice
    assert rep.ttfa_ms == pytest.approx(4.0, abs=0.01) and not rep.false_done
    text = replay.format_task(rep)
    assert re.search(r"obs\s+net\s+inf\s+act\s+verify\s+total", text) and "UNVERIFIED" in text and "TTFA" in text


def test_replay_flags_false_done():
    rep = replay.task_report(_row(outcomes=("verified", "unverified")))
    assert rep.false_done and "FALSE-DONE" in rep.flags and "FALSE-DONE" in replay.format_task(rep)
    assert not replay.is_false_done(_row(status="unverified", outcomes=("unverified",)))


def test_replay_old_rows_use_ms_as_inference_time():
    rep = replay.step_report({"step": 1, "ms": 12.5, "action": "click"})
    assert rep.stages["inf"] == 12.5 and rep.stages["obs"] is None and rep.total == 12.5


def test_replay_cli_reads_file_skips_garbage_and_exits_1_on_false_done(tmp_path, capsys):
    f = tmp_path / "six_clocks.jsonl"
    f.write_text("not json\n" + json.dumps(_row()) + "\n[1, 2]\n", encoding="utf-8")
    assert replay.main([str(f)]) == 0
    assert "press search" in capsys.readouterr().out
    with f.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(_row(outcomes=("unverified",))) + "\n")
    assert replay.main([str(f), "--json", "--last", "1"]) == 1
    data = json.loads(capsys.readouterr().out)
    assert data[0]["flags"] == ["UNVERIFIED", "FALSE-DONE"]
    assert replay.main([str(tmp_path / "missing.jsonl")]) == 0
    assert "no traces" in capsys.readouterr().out
