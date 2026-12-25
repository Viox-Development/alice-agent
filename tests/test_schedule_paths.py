"""alice/core/schedule.py: cron edge cases, broken saved times, project start failures and parse errors."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from alice.core import schedule
from alice.core.schedule import Cron, ScheduledTask, TaskStore, parse_task, start_project


def ts(s: str) -> float:
    return datetime.fromisoformat(s).timestamp()


# ----------------------------------------------------------------------- cron
def test_single_value_with_step_runs_to_the_end():
    assert Cron("5/20 * * * *").fields[0] == {5, 25, 45}


def test_day_and_weekday_both_restricted_match_either():
    c = Cron("0 9 1 * 1")  # the 1st of the month or any Monday
    assert c.next_after(datetime(2026, 12, 1, 9, 0)) == datetime(2026, 12, 7, 9, 0)  # next Monday
    assert c.next_after(datetime(2026, 12, 28, 9, 0)) == datetime(2027, 1, 1, 9, 0)  # the 1st comes first


def test_describe_day_and_month():
    text = Cron("30 7 15 6 *").describe()
    assert "07:30" in text and "15" in text and "June" in text


# ----------------------------------------------------------- broken saved times
def write(path, rows):
    path.write_text(json.dumps(rows), encoding="utf-8")


@pytest.mark.parametrize("bad", ["abc", None, True, [1], 1e30])
def test_bad_created_falls_back_to_now(tmp_path, bad):
    p = tmp_path / "tasks.json"
    write(p, [{"cron": "0 8 * * *", "prompt": "x", "created": bad}])
    t = TaskStore(p).tasks[0]
    assert isinstance(t.created, float) and t.created > 1e9


def test_nan_created_falls_back_to_now():
    assert ScheduledTask(cron="0 8 * * *", prompt="x", created=float("nan")).created > 1e9


@pytest.mark.parametrize("bad", ["dün", True, {"t": 1}, 1e30])
def test_bad_last_run_becomes_never(tmp_path, bad):
    p = tmp_path / "tasks.json"
    write(p, [{"cron": "0 9 * * *", "prompt": "y", "last_run": bad}])
    t = TaskStore(p).tasks[0]
    assert t.last_run is None and "son: never" in t.summary()


def test_one_bad_row_does_not_stop_due(tmp_path):
    p = tmp_path / "tasks.json"
    write(p, [{"cron": "0 8 * * *", "prompt": "a", "created": "abc"},
              {"cron": "0 9 * * *", "prompt": "b", "last_run": "dün", "created": ts("2026-12-01T00:00")}])
    store = TaskStore(p)
    due = store.due(ts("2026-12-01T09:05"))
    assert [t.prompt for t, _ in due] == ["b"]


def test_good_times_are_kept():
    t = ScheduledTask(cron="0 8 * * *", prompt="x", created=1_700_000_000, last_run=1_700_000_100.5)
    assert t.created == 1_700_000_000 and t.last_run == 1_700_000_100.5


# ----------------------------------------------------------------- due/summary
def test_due_skips_disabled_and_never_matching(tmp_path):
    store = TaskStore(tmp_path / "tasks.json")
    off = store.add(ScheduledTask(cron="* * * * *", prompt="off", enabled=False, created=ts("2026-12-01T00:00")))
    never = store.add(ScheduledTask(cron="* * * * *", prompt="never", created=ts("2026-12-01T00:00")))
    never.cron = "0 0 30 2 *"  # changed after creation: a date that never comes
    ok = store.add(ScheduledTask(cron="* * * * *", prompt="ok", created=ts("2026-12-01T00:00")))
    due = store.due(ts("2026-12-01T00:01"))
    assert [t.prompt for t, _ in due] == ["ok"]
    assert off.summary().count("sonraki: off") == 1
    assert "never comes" in never.summary()
    assert ok in store.tasks


# --------------------------------------------------------------- start_project
@pytest.fixture
def templates(monkeypatch):
    monkeypatch.setattr("alice.team_store.list_templates", lambda: [{"name": "Yedek", "goal": "yedekle"}])


def proj():
    return ScheduledTask(cron="0 8 * * *", prompt="", project="yedek")


def test_start_project_starter_error(templates):
    def boom(spec):
        raise OSError("folder missing")

    res = start_project(proj(), boom)
    assert schedule.is_project_failure(res) and "folder missing" in res


def test_start_project_no_pid(templates):
    res = start_project(proj(), lambda spec: "")
    assert schedule.is_project_failure(res) and "isn't ready" in res


# ----------------------------------------------------------------- parse_task
def test_parse_task_without_task_raises():
    router = SimpleNamespace(chat=lambda *a, **k: SimpleNamespace(text='{"cron": "0 8 * * *"}'))
    with pytest.raises(ValueError, match="no task"):
        parse_task("sabah hatırlat", router)


# ------------------------------------------------------------- a one-off whose time has passed
def _once(cron: str, now: str) -> str:
    passed = ScheduledTask(cron=cron, prompt="p", once=True).passed(datetime.fromisoformat(now))
    return passed.isoformat(timespec="minutes") if passed else ""


def test_a_one_off_time_that_has_passed_is_told_from_a_date_ahead():
    assert _once("0 9 25 12 *", "2026-12-25T10:00") == "2026-12-25T09:00"
    assert _once("0 10 25 12 *", "2026-12-25T10:00") == "2026-12-25T10:00"  # this very minute: the next match is in a year
    assert _once("55 23 31 12 *", "2027-01-01T00:05") == "2026-12-31T23:55"
    assert _once("5 10 25 12 *", "2026-12-25T10:00") == ""
    assert _once("0 9 5 1 *", "2026-12-25T10:00") == ""  # across New Year
    assert _once("0 9 25 10 *", "2026-12-25T10:00") == ""  # ten months ahead
    assert _once("0 9 29 2 *", "2026-12-25T10:00") == ""  # over a year ahead
    assert _once("0 9 * * *", "2026-12-25T10:00") == ""
    assert ScheduledTask(cron="0 9 25 12 *", prompt="p").passed(datetime(2026, 12, 25, 10)) is None  # repeats every year


def test_the_schedule_tool_refuses_a_one_off_time_that_has_passed(tmp_path):
    from alice.tools.base import ToolContext, ToolError
    from alice.tools.core import Schedule

    ctx, now = ToolContext(cwd=tmp_path, config=None), datetime.now()
    ago, soon = now - timedelta(hours=1), now + timedelta(days=100)
    with pytest.raises(ToolError, match=rf"has passed, it is {now:%Y-%m-%d}"):
        Schedule().run(ctx, "add", cron=f"{ago.minute} {ago.hour} {ago.day} {ago.month} *", prompt="call", once=True)
    assert TaskStore().tasks == []
    Schedule().run(ctx, "add", cron=f"{soon.minute} {soon.hour} {soon.day} {soon.month} *", prompt="call", once=True)
    assert len(TaskStore().tasks) == 1
