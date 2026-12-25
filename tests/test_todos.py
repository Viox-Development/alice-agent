"""The task list of a chat (alice/todos.py, the todo_write tool): numbered tasks changed one at a time, kept with the
chat, brought back after a summary, and a reminder when work goes on without it."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from alice import todos
from alice.tools.base import ToolContext, ToolError
from alice.tools.meta import TodoWrite
from tests.conftest import make_config, tool_call
from tests.test_jarvis import make_agent

@pytest.fixture
def ctx(workdir):
    return ToolContext(cwd=workdir, config=make_config({"brain": ["a:m1"]}))


T0 = 1_800_000_000.0
STATIC = Path(__file__).resolve().parents[1] / "alice" / "app" / "static"


def test_tasks_are_added_started_and_finished_with_their_times():
    rows, said = todos.change([], add=[{"content": "Fix the login\ntest", "description": "It fails on\nWindows"}, {"content": "Build"}], now=T0)
    assert todos.text(rows) == "[ ] #1 Fix the login test\n[ ] #2 Build"
    assert said[0].startswith("Added #1 · Fix the login test\n  added ") and said[0].endswith("\n  > It fails on\n  > Windows")
    rows, said = todos.change(rows, update=[{"id": 1, "status": "in_progress"}], now=T0 + 60)
    assert said[0].startswith("Started #1") and " · started " in said[0]
    rows, said = todos.change(rows, update=[{"id": "#1", "status": "completed"}, {"id": 2, "status": "in_progress"}], now=T0 + 120)
    assert [s.split(" · ")[0] for s in said] == ["Completed #1", "Started #2"]
    assert todos.text(rows) == "[x] #1 Fix the login test\n[~] #2 Build"
    assert (rows[0]["added"], rows[0]["started"], rows[0]["finished"]) == (T0, T0 + 60, T0 + 120)


def test_numbers_are_never_used_again_and_a_finished_list_makes_room():
    rows, _ = todos.change([], add=[{"content": "a"}, {"content": "b"}])
    rows, _ = todos.change(rows, update=[{"id": 1, "status": "deleted"}, {"id": 2, "status": "done"}])
    rows, _ = todos.change(rows, add=[{"content": "c"}])
    assert todos.text(rows) == "[ ] #3 c"


def test_a_task_waits_for_the_ones_before_it():
    rows, _ = todos.change([], add=[{"content": "a"}, {"content": "b", "after": [1]}])
    assert todos.text(rows).endswith("[ ] #2 b (after #1)")
    with pytest.raises(todos.TodoError, match="waits for #1"):
        todos.change(rows, update=[{"id": 2, "status": "in_progress"}])
    with pytest.raises(todos.TodoError, match="wait for itself"):
        todos.change(rows, update=[{"id": 1, "after": [2]}])
    rows, _ = todos.change(rows, update=[{"id": 1, "status": "done"}, {"id": 2, "status": "in_progress"}])
    assert todos.text(rows) == "[x] #1 a\n[~] #2 b"


@pytest.mark.parametrize("args,word", [
    ({"update": [{"id": 9, "status": "done"}]}, "no task #9.*#1"), ({"update": [{"id": 1, "status": "almost"}]}, "almost"),
    ({"add": [{"content": " "}]}, "needs content"), ({"add": "x"}, "lists of objects"),
])
def test_a_call_that_does_not_add_up_changes_nothing(ctx, args, word):
    tool = TodoWrite()
    tool.run(ctx, add=[{"content": "a"}])
    before = json.dumps(ctx.state["todos"])
    with pytest.raises(ToolError, match=word):
        tool.run(ctx, **{"add": [{"content": "new"}], **args})
    assert json.dumps(ctx.state["todos"]) == before
    assert tool.run(ctx).text == "[ ] #1 a"


def test_saved_rows_that_are_damaged_or_old_are_read():
    assert todos.clean("x") == [] and todos.clean(None) == []
    rows = todos.clean([{"content": "old", "status": "done"}, 3, {"content": ""}, {"id": 1, "content": "a", "added": "x"}, {"id": 1, "content": "b"}])
    assert [t["content"] for t in rows] == ["old", "a", "b"] and len({t["id"] for t in rows}) == 3 and "added" not in rows[1]


# ------------------------------------------------------------------------------------------------- the turn
def test_a_list_left_alone_while_work_goes_on_is_brought_up_once_per_stretch(workdir):
    steps = [tool_call("list_dir", {"path": "."}, cid=f"s{n}") for n in range(todos.STALE_STEPS + 2)]
    done = tool_call("todo_write", {"update": [{"id": 1, "status": "done"}]}, cid="e")
    agent, _, _ = make_agent([tool_call("todo_write", {"add": [{"content": "Look around", "status": "in_progress"}]}, cid="a"),
                              *steps, done, "Done."], workdir)
    assert agent.run_turn("look") == "Done."
    notes = [m["content"] for m in agent.messages if m.get("_nudge")]
    assert len(notes) == 1 and "[~] #1 Look around" in notes[0] and "todo_write" in notes[0]


def test_nothing_is_brought_up_without_a_list_or_when_it_is_finished(workdir):
    steps = [tool_call("list_dir", {"path": "."}, cid=f"s{n}") for n in range(todos.STALE_STEPS + 1)]
    agent, _, _ = make_agent([*steps, "Done."], workdir)
    agent.ctx.state["todos"] = [{"id": 1, "content": "a", "status": "done"}]
    agent.run_turn("look")
    assert not [m for m in agent.messages if m.get("_nudge")]


# ------------------------------------------------------------------------------------------------- the page
@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_the_page_reads_what_the_tool_writes(ctx):
    tool = TodoWrite()
    tool.run(ctx, add=[{"content": "Fix it · now", "description": "Line one\n[x] line two"}])
    text = tool.run(ctx, add=[{"content": "Build"}], update=[{"id": 1, "status": "in_progress"}]).text
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    view = (STATIC / "workview.js").read_text(encoding="utf-8")
    parts = [js[js.index("function parseTodo"):js.index("function todoRow")], view[view.index("function todoEvents"):view.index("// What a chat's history says")]]
    out = subprocess.run([str(shutil.which("node")), "-e", "".join(parts) + "const t = JSON.parse(process.argv[1]);"
                          "console.log(JSON.stringify([todoEvents(t), parseTodo(t), wvParsePlan(t)]))", json.dumps(text)], capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert out.returncode == 0, out.stderr
    events, rows, plan = json.loads(out.stdout)
    assert plan == rows  # the phone and the side pane read the same list
    assert [(e["what"], e["id"], e["text"]) for e in events] == [("Added", 2, "Build"), ("Started", 1, "Fix it · now")]
    assert [t[0] for t in events[1]["times"]] == ["added", "started"] and events[1]["about"] == ["Line one", "[x] line two"]
    assert rows == [{"state": "doing", "text": "Fix it · now"}, {"state": "", "text": "Build"}]


def test_the_list_is_kept_with_the_chat_and_counted_for_its_task(tmp_path, monkeypatch):
    from alice import session as sess
    from alice.work import _plan_of  # calls from before tasks had numbers

    monkeypatch.setenv("ALICE_HOME", str(tmp_path))
    rows, _ = todos.change([], add=[{"content": "a", "description": "why"}, {"content": "b"}], update=[], now=T0)
    sess.save("20260101-000000-abcd", [{"role": "system", "content": "s"}, {"role": "user", "content": "hi"}], tmp_path, {"todos": rows})
    assert todos.clean(sess.load_extra("20260101-000000-abcd")["todos"]) == rows
    old = {"function": {"name": "todo_write", "arguments": json.dumps({"todos": [{"content": "x", "status": "done"}]})}}
    assert _plan_of(old) == [1, 1] and _plan_of({"function": {"name": "todo_write", "arguments": '{"add": []}'}}) == []
