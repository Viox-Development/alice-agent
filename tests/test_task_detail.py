"""A task's detailed state and latest activity (#1396): only what was observed, never a guess."""

from __future__ import annotations

import json
import os

import pytest

from alice import work
from tests.test_side_pane import _run_pure, node

NOW = 1_800_000_000.0


def _row(**kw):
    return {"id": "t1", "state": "ready", "outcome": "", "activity": None, **kw}


def test_the_file_gives_the_latest_step_with_its_time(tmp_path):
    sessions = tmp_path / "sessions"
    sessions.mkdir()
    f = sessions / "t1.json"
    f.write_text(json.dumps({"messages": [
        {"role": "user", "content": "run the tests"},
        {"role": "assistant", "content": "Looking.", "tool_calls": [
            {"function": {"name": "read_file", "arguments": '{"path": "a.py"}'}},
            {"function": {"name": "run_command", "arguments": '{"command": "pytest -q", "timeout": 60}'}}]},
    ]}), encoding="utf-8")
    os.utime(f, (NOW - 120, NOW - 120))
    meta = {"t1": {"title": "Tests", "task": work.task_meta("main")}, "t2": {"title": "Empty", "task": {}}}
    rows = {r["id"]: r for r in work.list_tasks(meta, set(), sessions)}
    assert rows["t1"]["activity"] == {"kind": "tool", "text": "run_command pytest -q", "at": NOW - 120}
    assert rows["t2"]["activity"] is None  # no file, nothing done: nothing is made up


def test_a_last_answer_is_the_latest_activity(tmp_path):
    sessions = tmp_path / "sessions"
    sessions.mkdir()
    (sessions / "t1.json").write_text(json.dumps({"messages": [
        {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "grep", "arguments": "{}"}}]},
        {"role": "assistant", "content": "All  green."}]}), encoding="utf-8")
    row = work.list_tasks({"t1": {"task": {}}}, set(), sessions)[0]
    assert (row["activity"]["kind"], row["activity"]["text"]) == ("answer", "All green.")


@pytest.mark.parametrize(("outcome", "phase", "words"), [
    ("done", "finished", ""),
    ("needs_user", "needs_answer", "Waiting for your reply"),
    ("step_limit", "stopped", "step limit"),
    ("budget", "stopped", "token budget"),
    ("denied", "stopped", "refused actions"),
    ("error", "stopped", "no model could answer"),
    ("unfinished", "stopped", "steps left"),
    ("stopped", "stopped", "by hand"),
    ("", "unknown", "was not recorded"),  # an end never recorded is not called finished
])
def test_an_ended_task_says_how_it_ended(outcome, phase, words):
    out = work.task_status(_row(outcome=outcome), now=NOW)
    assert out["phase"] == phase and words in out["reason"]


def test_a_planned_limit_resume_is_a_wait_with_its_time():
    out = work.task_status(_row(outcome="limit"), resume_at=NOW + 600, now=NOW)
    assert out["phase"] == "limit_wait" and "continues by itself at" in out["reason"]


def test_an_archived_task_is_done():
    assert work.task_status(_row(state="done", outcome="error"), now=NOW)["phase"] == "done"


def _live(**kw):
    return {"busy": True, "last_step": NOW - 5, "pending": [], "activity": None, **kw}


def test_a_running_task_shows_its_live_step():
    act = {"kind": "tool", "text": "run_command npm test", "at": NOW - 5}
    out = work.task_status(_row(state="running", activity={"kind": "answer", "text": "old", "at": NOW - 900}),
                           _live(activity=act), now=NOW)
    assert out["phase"] == "working" and out["reason"] == ""
    assert out["activity"] == {**act, "live": True}


def test_a_running_task_waiting_for_approval_or_an_answer_needs_you():
    perm = {"type": "permission", "name": "run_command", "summary": "rm -rf build"}
    out = work.task_status(_row(state="running"), _live(pending=[perm]), now=NOW)
    assert out["phase"] == "needs_approval" and out["reason"] == "Waiting for your approval: run_command rm -rf build"
    ask = {"type": "ask_choice", "question": "Which branch?", "options": ["a", "b"]}
    out = work.task_status(_row(state="running"), _live(pending=[ask]), now=NOW)
    assert out["phase"] == "needs_answer" and out["reason"] == "Waiting for your answer: Which branch?"


def test_a_quiet_running_task_stays_running_and_says_how_long():
    out = work.task_status(_row(state="running", outcome="done"), _live(last_step=NOW - 40 * 60), now=NOW)
    assert out["phase"] == "quiet" and "No step for 40 min" in out["reason"]  # never "finished" from silence


def test_a_running_row_without_an_open_chat_is_still_working():
    out = work.task_status(_row(state="running", outcome="done"), None, now=NOW)
    assert out["phase"] == "working"


def test_the_app_ui_records_the_latest_step():
    from alice.app.server import AppUI

    class Bus:
        def publish(self, ev):
            pass

    ui = AppUI(Bus(), "t1")
    assert ui.activity is None
    ui.stream_start()
    assert ui.activity["kind"] == "model"
    ui.tool_start("c1", "run_command", "pytest  -q")
    assert (ui.activity["kind"], ui.activity["text"]) == ("tool", "run_command pytest -q")


@node
def test_both_screens_read_the_phase_and_the_line():
    out = _run_pure("""
      const ago = (ts) => (1800000000 - ts) + "s ago";
      const t = (o) => wvTaskState(o), l = (o) => wvTaskLine(o, ago);
      const tool = {kind: "tool", text: "run_command pytest", at: 1799999990};
      return {
        state: [t({state: "running", phase: "needs_approval"}), t({state: "ready", phase: "needs_answer"}),
                t({state: "running", phase: "quiet"}), t({state: "ready", phase: "unknown"}),
                t({state: "ready", phase: "limit_wait"}), t({state: "ready", outcome: "done", phase: "finished"})],
        line: [l({phase: "working", activity: tool}),
               l({phase: "needs_approval", reason: "Waiting for your approval: x", activity: tool}),
               l({phase: "stopped", reason: "Stopped by hand", activity: tool}),
               l({phase: "working", activity: {kind: "model", at: 1799999999}}),
               l({phase: "finished", activity: {kind: "answer", text: "Done.", at: 1799999000}}),
               l({phase: "working", activity: null}), l({})],
        label: wvStateLabel("unknown"),
      };
    """)
    assert out["state"] == ["needs", "needs", "run", "unknown", "wait", "review"]
    assert out["line"] == ["run_command pytest · 10s ago",
                           "Waiting for your approval: x · last: run_command pytest · 10s ago",
                           "Stopped by hand",
                           "The model is answering · 1s ago",
                           "Answered: Done. · 1000s ago",
                           "No activity recorded yet", ""]
    assert out["label"] == "Ended, outcome not recorded"
