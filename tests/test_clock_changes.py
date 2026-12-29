"""Scheduled jobs when the clock moves: the hour that comes twice when summer time ends, and a clock that was ahead."""

import time
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pytest

from alice.core import schedule
from alice.core import tasks as core_tasks

BERLIN = ZoneInfo("Europe/Berlin")


class InBerlin(datetime):
    """Local time as a computer in Berlin has it, on any computer."""

    @classmethod
    def fromtimestamp(cls, ts, tz=None):
        d = datetime.fromtimestamp(ts, BERLIN)
        return cls(d.year, d.month, d.day, d.hour, d.minute, d.second, d.microsecond, fold=d.fold)

    def timestamp(self):
        return datetime(self.year, self.month, self.day, self.hour, self.minute, self.second, self.microsecond,
                        BERLIN, fold=self.fold).timestamp()


def utc(*at):
    return datetime(*at, tzinfo=timezone.utc).timestamp()


@pytest.mark.parametrize("last", [utc(2026, 10, 25, 1, 10), utc(2026, 10, 25, 1, 30)])  # 02:10 and 02:30, second pass
def test_the_next_run_is_after_the_last_one_in_the_repeated_hour(monkeypatch, last):
    monkeypatch.setattr(schedule, "datetime", InBerlin)
    for cron in ("* * * * *", "*/15 * * * *", "30 2 * * *"):
        assert schedule.Cron(cron).next_after(InBerlin.fromtimestamp(last)).timestamp() > last


def test_a_quarter_hourly_job_does_not_run_every_minute_when_summer_time_ends(monkeypatch, tmp_path):
    monkeypatch.setattr(schedule, "datetime", InBerlin)
    store = schedule.TaskStore(tmp_path / "tasks.json")
    start = utc(2026, 10, 25, 1, 0)  # 02:00, second pass
    task = store.add(schedule.ScheduledTask(cron="*/15 * * * *", prompt="x", created=start - 60, last_run=start))
    runs = 0
    for at in range(int(start) + 60, int(start) + 3600, 60):
        if store.due(at):
            runs += 1
            store.mark_run(task, "ok", at)
    assert runs == 3


def test_a_quarter_hourly_job_does_not_stand_still_for_the_second_hour(monkeypatch, tmp_path):
    monkeypatch.setattr(schedule, "datetime", InBerlin)
    store = schedule.TaskStore(tmp_path / "tasks.json")
    start = utc(2026, 10, 25, 0, 0)  # 02:00, first pass
    task = store.add(schedule.ScheduledTask(cron="*/15 * * * *", prompt="x", created=start - 60, last_run=start))
    runs = []
    for at in range(int(start) + 60, int(start) + 2 * 3600 + 60, 60):
        if store.due(at):
            runs.append((at - int(start)) // 60)
            store.mark_run(task, "ok", at)
    assert runs == [15, 30, 45, 60, 75, 90, 105, 120]


@pytest.fixture
def clock(monkeypatch):
    """The computer's clock, moved by the test."""
    at = [time.time()]
    monkeypatch.setattr(time, "time", lambda: at[0])
    return at


def test_a_job_that_last_ran_with_the_clock_ahead_runs_again(tmp_path, clock):
    now = clock[0]
    store = schedule.TaskStore(tmp_path / "tasks.json")
    store.add(schedule.ScheduledTask(cron="* * * * *", prompt="x", created=now - 60, last_run=now + 10 * 86400))
    assert not store.due(clock[0])
    clock[0] += 90
    assert store.due(clock[0])


def test_a_reminder_made_with_the_clock_ahead_still_comes(tmp_path, clock):
    now = clock[0]
    store = schedule.TaskStore(tmp_path / "tasks.json")
    soon = datetime.fromtimestamp(now + 180)
    cron = f"{soon.minute} {soon.hour} {soon.day} {soon.month} *"
    store.add(schedule.ScheduledTask(cron=cron, prompt="x", once=True, created=now + 10 * 86400))
    assert not store.due(clock[0])
    clock[0] += 240
    assert store.due(clock[0])


def test_a_background_task_fired_with_the_clock_ahead_fires_again(tmp_path, clock):
    book = core_tasks.TaskBook(tmp_path / "tasks.db")
    task = book.save(core_tasks.Task(name="t", responsibility="x", trigger={"type": "schedule", "cron": "* * * * *"}))
    book.set_state(task.id, armed=clock[0] - 60, last_fire=clock[0] + 10 * 86400)
    triggers = core_tasks.Triggers(book)
    assert triggers.check(task, clock[0]) is None
    clock[0] += 90
    assert triggers.check(task, clock[0])
