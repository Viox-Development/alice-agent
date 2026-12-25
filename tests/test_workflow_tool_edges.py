"""workflow tool edges: script sources and size limits, run ids, limits from the config, resume ceilings, the live
publisher, the report text, budget_tokens validation, and a foreground run stopped by the chat."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from alice.config import alice_home
from alice.tools import workflow as wf
from alice.tools.base import ToolContext, ToolError
from alice.workflow.spawn import TAINT_FILE
from tests.test_agent import make_agent
from tests.test_workflow_tool import META, _blocked_agent, ended


def _ctx(workdir, agent_cfg=None, **state):
    cfg = SimpleNamespace(agent=agent_cfg or {})
    return ToolContext(cwd=workdir, config=cfg, state=state)


def _run_folder(run_id="wf7", script=META + "return 1", **files):
    d = alice_home() / "workflows" / run_id
    d.mkdir(parents=True, exist_ok=True)
    (d / "script.py").write_text(script, encoding="utf-8")
    for name, text in files.items():
        (d / name.replace("_", ".", 1)).write_text(text, encoding="utf-8")
    return d


# ------------------------------------------------------------------------------------------------ sources
def test_script_file_too_large_or_unreadable(workdir, monkeypatch):
    big = workdir / "big.py"
    big.write_text("x", encoding="utf-8")
    monkeypatch.setattr(wf, "MAX_SOURCE", 0)
    with pytest.raises(ToolError, match="too large for a workflow script"):
        wf._read(big)
    with pytest.raises(ToolError, match="can't read the workflow script"):
        wf._read(workdir / "missing.py")


def test_find_reads_a_script_by_path(workdir):
    (workdir / "flows").mkdir()
    (workdir / "flows" / "x.py").write_text(META + "return 2", encoding="utf-8")
    assert wf.find(workdir, "flows/x.py").endswith("return 2")


def test_network_paths_are_refused(workdir):
    with pytest.raises(ToolError, match="network paths are not opened"):
        wf.find(workdir, "//server/share/x.py")
    with pytest.raises(ToolError, match="network paths are not opened"):
        wf.source_of(_ctx(workdir), script_path="//server/share/x.py")


def test_broken_saved_scripts_are_skipped(workdir):
    d = workdir / ".alice" / "workflows"
    d.mkdir(parents=True)
    (d / "bad.py").write_text("not a workflow", encoding="utf-8")
    (d / "good.py").write_text(META + "return 1", encoding="utf-8")
    assert list(wf.saved(workdir)) == ["demo", "deep-research"]


def test_script_path_is_read_relative_to_the_chat(workdir):
    (workdir / "s.py").write_text(META + "return 3", encoding="utf-8")
    assert wf.source_of(_ctx(workdir), script_path="s.py").endswith("return 3")


def test_resume_from_alone_reads_the_runs_script():
    _run_folder("wf7", META + "return 7")
    assert wf.source_of(_ctx(Path(".")), resume_from="wf7").endswith("return 7")


def test_run_id_without_a_script_is_unknown():
    (alice_home() / "workflows" / "wf8").mkdir(parents=True)
    with pytest.raises(ToolError, match="there is no workflow run wf8"):
        wf.run_dir("wf8")


# ------------------------------------------------------------------------------------------------ limits
def test_limits_from_config_are_clamped_and_bad_values_ignored(workdir):
    assert wf.limits(_ctx(workdir, {"workflow_max_agents": "5000", "workflow_concurrency": 99})) == (1000, 16)
    assert wf.limits(_ctx(workdir, {"workflow_max_agents": "lots", "workflow_concurrency": "x"})) == (200, None)
    assert wf.limits(ToolContext(cwd=workdir, config=None)) == (200, None)


def test_left_of_a_resumed_runs_ceiling():
    d = _run_folder("wf7", budget_json="1000", result_json='{"spent": 400}')
    assert wf._left("wf7", d) == 600
    (d / "result.json").write_text('{"spent": 1000}', encoding="utf-8")
    with pytest.raises(ToolError, match="used up its token budget \\(1,000 of 1,000\\)"):
        wf._left("wf7", d)
    (d / "budget.json").write_text("null", encoding="utf-8")
    assert wf._left("wf7", d) is None


def test_left_survives_a_hand_edited_result_file():
    # A non-numeric "spent" used to escape as a ValueError and break the resume.
    d = _run_folder("wf7", budget_json="1000", result_json='{"spent": "lots"}')
    assert wf._left("wf7", d) is None
    (d / "result.json").write_text("[1, 2]", encoding="utf-8")
    assert wf._left("wf7", d) is None


def test_target_left_counts_the_runs_of_this_request(workdir):
    runs = [SimpleNamespace(snapshot=lambda: {"spent": 300}), SimpleNamespace(snapshot=lambda: {"spent": None})]
    ctx = _ctx(workdir, workflow_budget=1000, workflow_budget_runs=runs)
    assert wf.target_left(ctx) == 700
    ctx.state["workflow_budget"] = 300
    with pytest.raises(ToolError, match="token target \\(300\\) is used up"):
        wf.target_left(ctx)


def test_stored_args_missing_or_broken():
    d = _run_folder("wf7")
    assert wf._stored_args(d) is None
    (d / "args.json").write_text("{nope", encoding="utf-8")
    assert wf._stored_args(d) is None


# ------------------------------------------------------------------------------------------------ budget_tokens
def test_negative_budget_is_refused_before_anything_starts(workdir):
    agent, _, _ = make_agent(["x"], workdir)
    with pytest.raises(ToolError, match="budget_tokens must be positive"):
        wf.Workflow().run(agent.ctx, script=META + "return 1", budget_tokens=-1)
    assert not wf.registry(agent.ctx)


def test_non_numeric_budget_is_a_tool_error(workdir):
    agent, _, _ = make_agent(["x"], workdir)
    with pytest.raises(ToolError, match="whole number of tokens"):
        wf.Workflow().run(agent.ctx, script=META + "return 1", budget_tokens="many")


# ------------------------------------------------------------------------------------------------ starting
def test_not_in_a_child_or_plan_mode(workdir):
    with pytest.raises(ToolError, match="can't be started in this context"):
        wf.start(_ctx(workdir), META + "return 1")
    child = SimpleNamespace(is_child=True)
    with pytest.raises(ToolError, match="can't be started in this context"):
        wf.start(_ctx(workdir, agent=child), META + "return 1")
    planner = SimpleNamespace(is_child=False, permissions=SimpleNamespace(mode="plan"))
    with pytest.raises(ToolError, match="plan mode"):
        wf.start(_ctx(workdir, agent=planner), META + "return 1")


def test_a_running_run_cannot_be_resumed(workdir):
    agent, gate, started, _ = _blocked_agent(workdir)
    entry = wf.start(agent.ctx, META + 'return await agent("a")')
    assert started.wait(20)
    with pytest.raises(ToolError, match="wf1 is still running; stop it first"):
        wf.start(agent.ctx, META + "return 1", resume_from="wf1")
    wf.stop(entry)
    gate.set()
    ended(entry)


def test_resume_takes_the_stored_args_and_the_rest_of_the_ceiling(workdir):
    agent, _, _ = make_agent(lambda *a, **k: "ok", workdir)
    first = wf.Workflow().run(agent.ctx, script=META + "return [args, budget.total]", args=[1, 2], budget_tokens=900)
    assert "900" in first.text
    folder = wf.run_dir("wf1")
    (folder / "result.json").write_text(json.dumps({**json.loads((folder / "result.json").read_text()), "spent": 100}),
                                        encoding="utf-8")
    again = wf.Workflow().run(agent.ctx, resume_from="wf1").text
    assert "800" in again and "1,\n  2" in again  # args from the first run, 900 less the 100 spent


def test_a_failing_budget_file_write_does_not_stop_the_run(workdir, monkeypatch):
    agent, _, _ = make_agent(lambda *a, **k: "ok", workdir)
    real = Path.write_text

    def flaky(self, *a, **k):
        if self.name == "budget.json":
            raise OSError("disk full")
        return real(self, *a, **k)

    monkeypatch.setattr(Path, "write_text", flaky)
    out = wf.Workflow().run(agent.ctx, script=META + "return 5")
    assert out.text.startswith("[Workflow wf1 · demo finished]")


def test_old_runs_are_forgotten_past_keep(workdir, monkeypatch):
    monkeypatch.setattr(wf, "KEEP", 2)
    agent, _, _ = make_agent(lambda *a, **k: "ok", workdir)
    for _ in range(4):
        wf.Workflow().run(agent.ctx, script=META + "return 1")
    assert list(wf.registry(agent.ctx)) == ["wf2", "wf3", "wf4"]  # two finished ones and the newest


# ------------------------------------------------------------------------------------------------ registry
def test_live_finds_a_run_of_a_closed_chat():
    run = SimpleNamespace(id="wf5", status="running")
    wf._live["/x/script.py"] = wf.Entry(run=run, sid="s1")
    try:
        assert wf.live("wf5", "s1").run is run and wf.live("wf5", "s2") is None
        assert wf.any_running()
        stopped = []
        run.stop = lambda: stopped.append(1)
        wf.stop_session("s1")
        wf.stop_session("")
        assert stopped == [1]
    finally:
        wf._live.pop("/x/script.py", None)


def test_revived_skips_rows_without_an_id_and_keeps_live_snapshots():
    run = SimpleNamespace(snapshot=lambda: {"id": "wf5", "status": "running"}, status="running")
    wf._live["/y/script.py"] = wf.Entry(run=run)
    try:
        rows = wf.revived([None, "x", {"status": "done"}, {"id": "wf5", "script_path": "/y/script.py"}])
        assert rows == [{"id": "wf5", "status": "running"}]
    finally:
        wf._live.pop("/y/script.py", None)


def test_active_and_stop_runs_on_an_empty_chat(workdir):
    ctx = _ctx(workdir)
    assert not wf.active(ctx) and wf.stop_runs(ctx) == 0 and wf.export(ctx) == []


# ------------------------------------------------------------------------------------------------ publisher
def test_publisher_without_an_interface_or_before_ready_does_nothing():
    entry = wf.Entry()
    wf._publisher(SimpleNamespace(), entry)()  # no ui at all
    sent = []
    ui = SimpleNamespace(publish=sent.append)
    publish = wf._publisher(SimpleNamespace(ui=ui), entry)
    publish(True)
    assert sent == []  # not ready yet


def test_publisher_throttles_then_sends_the_last_state_and_survives_a_broken_ui():
    entry = wf.Entry(snap={"id": "wf1", "status": "running"})
    entry.ready.set()
    sent = []
    publish = wf._publisher(SimpleNamespace(ui=SimpleNamespace(publish=sent.append)), entry)
    publish()
    publish()  # within LIVE_EVERY: a timer sends it later
    assert len(sent) == 1 and entry._timer is not None
    deadline = time.time() + 5
    while len(sent) < 2 and time.time() < deadline:
        time.sleep(0.02)
    assert len(sent) == 2 and sent[-1]["type"] == "workflow"

    def broken(ev):
        raise RuntimeError("window closed")

    wf._publisher(SimpleNamespace(ui=SimpleNamespace(publish=broken)), entry)(True)  # no exception


def test_publisher_tags_bus_events_with_the_chat():
    entry = wf.Entry(snap={"id": "wf1"}, sid="chat-9")
    entry.ready.set()
    got = []
    ui = SimpleNamespace(bus=SimpleNamespace(publish=got.append))
    wf._publisher(SimpleNamespace(ui=ui), entry)(True)
    assert got[0]["sid"] == "chat-9" and got[0]["type"] == "workflow"


def test_deliverer_prefers_the_chat_that_started_the_run(workdir):
    got = []
    ctx = _ctx(workdir, deliver_to=lambda sid, text: got.append((sid, text)), deliver=lambda t: got.append(t))
    wf._deliverer(ctx, "s1")("hello")
    assert got == [("s1", "hello")]
    assert wf._deliverer(_ctx(workdir, deliver=got.append), "s1") == got.append


def test_a_stopped_run_lets_an_idle_chat_close():
    done = threading.Event()
    entry = wf.Entry(run=SimpleNamespace(status="stopped"))
    entry.ready.set()
    wf._ended(entry, lambda force=False: None, deliver=lambda t: pytest.fail("no message for a stop"),
              idle=done.set)
    assert done.wait(5)


# ------------------------------------------------------------------------------------------------ report
def _entry(snap, value=None, kept=(), tainted=""):
    return wf.Entry(run=SimpleNamespace(snapshot=lambda: snap, value=value, status=snap.get("status")),
                    spawn=SimpleNamespace(kept=list(kept), tainted=tainted))


def test_report_cuts_long_results_and_lists_worktrees(monkeypatch):
    monkeypatch.setattr(wf, "RESULT_CHARS", 10)
    snap = {"id": "wf2", "name": "n", "status": "done", "script_path": "/r/wf2/script.py", "spent": 1234, "secs": 3,
            "phases": [{"agents": [{"status": "done"}, {"status": "failed"}]}], "log": ["one", "two"]}
    text = wf.report(_entry(snap, value="x" * 30, kept=["/w/a"]))
    assert text.startswith("[Workflow wf2 · n finished]\n2 agents (1 without a result), 1,234 tokens, 3 s")
    assert "x" * 10 + "\n... [20 characters more in" in text and "result.json]" in text
    assert "Log:\n- one\n- two" in text and "Worktrees:\n- /w/a" in text


def test_report_of_a_failed_run_and_of_outside_content():
    snap = {"id": "wf3", "name": "n", "status": "failed", "script_path": "/r/wf3/script.py", "error": "boom"}
    text = wf.report(_entry(snap))
    assert "[Workflow wf3 · n failed]" in text and "Error: boom" in text
    marked = wf.report(_entry({**snap, "status": "done"}, value={"k": 1}, tainted="web pages"))
    assert "web pages" in marked and '"k": 1' in marked


# ------------------------------------------------------------------------------------------------ the tool
def test_stop_of_a_run_that_is_not_running(workdir):
    ctx = _ctx(workdir)
    wf.registry(ctx)["wf1"] = wf.Entry(snap={"status": "done"})
    assert wf.Workflow().run(ctx, stop="wf1").text == "wf1 is not running (done)"
    assert wf.Workflow().risk_for({"stop": "wf1"}) == "read" and wf.Workflow().summary({"stop": "wf1"}) == "stop wf1"


def test_summary_names_meta_phases_and_resume(workdir):
    agent, _, _ = make_agent(["x"], workdir)
    s = wf.Workflow().summary_for(agent.ctx, {"script": META + "return 1", "resume_from": "wf1"})
    assert s.startswith("demo: demo run · ") and "Work" in s and s.endswith("wf1 ↻")
    assert wf.Workflow().summary({"script": "broken"}) in ("workflow script", "iş akışı betiği")
    assert wf.Workflow().summary({"name": "nightly"}) == "nightly"


def test_foreground_run_stopped_by_the_chat(workdir):
    agent, gate, started, _ = _blocked_agent(workdir)
    agent.ctx.state.pop("deliver")
    cancel = threading.Event()
    agent.ctx.cancelled = cancel.is_set
    box = []
    t = threading.Thread(target=lambda: box.append(wf.Workflow().run(agent.ctx, script=META + 'return await agent("a")')))
    t.start()
    assert started.wait(20)
    cancel.set()
    t.join(30)
    gate.set()
    assert box and "stopped" in box[0].text.splitlines()[0]


def test_a_resumed_run_keeps_the_outside_content_mark(workdir):
    agent, _, _ = make_agent(lambda *a, **k: "ok", workdir)
    wf.Workflow().run(agent.ctx, script=META + "return 1")
    (wf.run_dir("wf1") / TAINT_FILE).write_text("web pages", encoding="utf-8")
    out = wf.Workflow().run(agent.ctx, resume_from="wf1").text
    assert "web pages" in out
    assert (wf.run_dir("wf2") / TAINT_FILE).read_text(encoding="utf-8") == "web pages"


def test_args_that_only_look_like_json_stay_text(workdir):
    agent, _, _ = make_agent(lambda *a, **k: "ok", workdir)
    out = wf.Workflow().run(agent.ctx, script=META + "return args", args="[draft notes").text
    assert "\n\n[draft notes\n\n" in out


def test_an_error_while_waiting_stops_the_run(workdir):
    agent, gate, started, _ = _blocked_agent(workdir)
    agent.ctx.state.pop("deliver")
    calls = []

    def cancelled():
        if started.is_set():
            raise KeyboardInterrupt
        calls.append(1)
        return False

    agent.ctx.cancelled = cancelled
    with pytest.raises(KeyboardInterrupt):
        wf.Workflow().run(agent.ctx, script=META + 'return await agent("a")')
    entry = wf.registry(agent.ctx)["wf1"]
    gate.set()
    ended(entry)
    assert entry.status == "stopped"
