"""A scheduled reminder reaches the user: at night, during a game, when no model answers, on the phone, and after a
core that ended while the job ran."""

from __future__ import annotations

import time
from datetime import datetime
from types import SimpleNamespace

import pytest

from alice.app import remote
from alice.app.web_notify import from_notification
from alice.core import notify, service
from alice.core.modes import ModeManager, Policy
from alice.core.notify import Notification, Notifier
from alice.core.schedule import RETRY_AFTER, JobFailed, ScheduledTask, TaskStore
from alice.core.store import Store
from tests.conftest import make_config

NOW = 1_760_000_000


def _core(tmp_path, mode="normal", run_agent=lambda p: "ok"):
    """A core whose notifier is the real one, in a mode; what is shown lands in `shown`."""
    cfg = make_config({"brain": ["a:m"], "fast": ["a:m"]})
    store = Store(tmp_path / "core.db")
    core = service.Core(cfg, store=store, monitors=[], tasks=TaskStore(tmp_path / "tasks.json"), run_agent=run_agent)
    core.modes.current = mode
    shown: list[Notification] = []
    core.notifier.channels = [lambda n, pol: shown.append(n)]
    return core, shown


def _run(core, task):
    core.tasks.add(task)
    core.running_tasks.add(task.id)
    core._run_task(task, late=False)
    return core.tasks.get(task.id)


def _no_model(prompt):
    raise JobFailed("No model answered.")


@pytest.fixture(autouse=True)
def no_toast(monkeypatch):
    monkeypatch.setattr(notify, "desktop_notify", lambda n: False)


@pytest.mark.parametrize("mode", ["quiet", "flight"])
@pytest.mark.parametrize("kind", [{"once": True}, {"remind": True}])
def test_a_reminder_is_shown_at_night_and_during_a_game(tmp_path, mode, kind):
    core, shown = _core(tmp_path, mode, lambda p: "Take your medicine.")
    _run(core, ScheduledTask("0 7 * * *", "medicine", description="medicine", **kind))
    assert [(n.body, n.severity) for n in shown] == [("Take your medicine.", "info")]


def test_other_work_waits_for_the_end_of_the_night(tmp_path):
    core, shown = _core(tmp_path, "quiet", lambda p: "backed up")
    core._update_mode = lambda now: None
    core._held_results("quiet", time.time() - 5)
    _run(core, ScheduledTask("0 3 * * *", "back up", description="backup"))
    assert shown == []
    core.modes.current = "flight"
    core._held_results("flight", time.time() + 1)
    assert shown == []
    core.modes.current = "normal"
    core._held_results("normal", time.time() + 1)
    core._held_results("normal", time.time() + 2)
    assert [n.body for n in shown] == ["backed up"]


def test_a_reminder_no_model_answers_gives_its_own_words(tmp_path):
    core, shown = _core(tmp_path, run_agent=_no_model)
    left = _run(core, ScheduledTask("0 7 * * *", "Take your medicine", description="medicine", once=True, remind=True))
    assert [(n.title, n.body, n.severity) for n in shown] == [("Task: medicine", "Take your medicine", "info")]
    assert left is None


def test_a_one_time_job_no_model_answers_is_tried_again_and_then_kept(tmp_path):
    core, shown = _core(tmp_path, run_agent=_no_model)
    task = ScheduledTask("0 7 1 1 *", "look at the news", description="news", once=True, last_run=NOW)
    left = _run(core, task)
    assert left.enabled and left.tries == 1 and abs(left.retry_at - time.time() - RETRY_AFTER[0]) < 5
    assert len(shown) == 1 and "No model answered." in shown[0].body and shown[0].severity == "warn"
    assert core.tasks.due(time.time()) == [] and core.tasks.due(left.retry_at + 1) == [(left, False)]
    # the file has it: a new core goes on from there
    assert TaskStore(core.tasks.path).due(left.retry_at + 1)[0][0].id == task.id
    for _again in RETRY_AFTER[1:]:
        core._run_task(left, late=False)
        assert left.enabled and len(shown) == 1  # said once
    core._run_task(left, late=False)
    assert not left.enabled and left.retry_at is None and len(shown) == 2 and "No model answered." in shown[-1].body
    core.run_agent = lambda p: "read"
    left.pending = True  # "run now" on the Tasks page
    assert core.tasks.due(time.time()) == [(left, False)]
    core._run_task(left, late=False)
    assert core.tasks.tasks == [] and shown[-1].body == "read"


def test_a_job_that_had_begun_is_not_done_twice(tmp_path):
    def broke(prompt):
        raise JobFailed("The model left.", started=True)

    core, shown = _core(tmp_path, run_agent=broke)
    left = _run(core, ScheduledTask("0 7 1 1 *", "tidy up", once=True))
    assert not left.enabled and left.retry_at is None and len(shown) == 1 and shown[0].severity == "warn"


def test_a_job_cut_off_by_the_end_of_the_core_runs_at_the_next_start(tmp_path):
    store = TaskStore(tmp_path / "tasks.json")
    cut = store.add(ScheduledTask("0 7 1 1 *", "remind me", once=True))
    daily = store.add(ScheduledTask("0 7 * * *", "weather"))
    for t in (cut, daily):
        store.mark_run(t, "(running)", NOW)
    again = TaskStore(tmp_path / "tasks.json")
    again.pick_up()
    assert [t.pending for t in again.tasks] == [True, False]


@pytest.mark.parametrize("reason,tools,started", [("error", [], False), ("limit", [], False),
                                                  ("error", [{"role": "tool"}], True), ("", [], None)])
def test_the_runner_tells_a_failed_turn_from_an_answer(monkeypatch, tmp_path, reason, tools, started):
    import alice.agent
    import alice.decider
    import alice.providers.router
    import alice.tools

    class FakeAgent:
        def __init__(self, *a, **k):
            self.halt_reason, self.messages = reason, tools

        def run_turn(self, prompt):
            return "None of the models could answer.\n\nNo key is set.\n\nPick another." if reason else "Done."

    gone = SimpleNamespace(close=lambda: None)
    monkeypatch.setattr(alice.agent, "Agent", FakeAgent)
    monkeypatch.setattr(alice.providers.router, "Router", lambda *a, **k: gone)
    monkeypatch.setattr(alice.decider.Decider, "from_config", staticmethod(lambda *a: gone))
    monkeypatch.setattr(alice.tools, "all_tools", lambda cfg: [])
    monkeypatch.setattr(alice.tools, "cleanup", lambda ctx: None)
    run = service.make_agent_runner(make_config({"brain": ["a:m"], "fast": ["a:m"]}), tmp_path)
    if not reason:
        assert run("x") == "Done."
        return
    with pytest.raises(JobFailed, match="No key is set.") as e:
        run("x")
    assert e.value.started is started


def test_the_phone_gets_a_reminder_at_once_and_can_read_it_later(tmp_path, monkeypatch):
    core, _shown = _core(tmp_path, "quiet", lambda p: "Take your medicine.")
    told = []
    core.tell_phone = lambda title, text: told.append((title, text))
    _run(core, ScheduledTask("0 7 * * *", "medicine", description="medicine", once=True))
    _run(core, ScheduledTask("0 3 * * *", "back up", description="backup"))
    assert told == [("Task: medicine", "Take your medicine.")]
    core.modes.current = "normal"
    _run(core, ScheduledTask("0 3 * * *", "back up", description="backup"))
    monkeypatch.setattr("alice.core.store.Store", lambda: Store(tmp_path / "core.db"))
    rows = [(e["title"], e["phone"]) for e in remote.status()["events"] if e["kind"] == "task"]
    assert sorted(rows) == [("Task: backup", False), ("Task: medicine", True)]


def test_the_web_page_in_front_does_not_hide_a_reminder():
    assert from_notification(Notification("Task: medicine", "Now", topic="reminder", kind="task", asked=True))["asked"]
    assert "asked" not in from_notification(Notification("Task: backup", "ok", topic="task", kind="task"))


def test_an_editor_left_open_does_not_keep_the_night_away():
    mm = ModeManager({"quiet_hours": "23:00-07:00"})
    assert mm.detect(["code.exe"], datetime(2026, 1, 1, 3)) == "quiet"
    assert mm.detect(["code.exe"], datetime(2026, 1, 1, 12)) == "dev"
    assert mm.detect(["code.exe", "aces.exe"], datetime(2026, 1, 1, 3)) == "flight"


def test_only_what_was_asked_for_passes_a_mode(tmp_path):
    n = Notifier(Store(tmp_path / "core.db"), lambda: Policy("quiet", min_severity="warn", voice=False), desktop=False)
    assert n.send(Notification("a", asked=True)) and not n.send(Notification("b"))
