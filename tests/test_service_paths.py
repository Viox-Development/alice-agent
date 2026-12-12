"""alice/core/service.py: the failure paths of the tick and the background jobs, the tray and the core log.

Every external piece (memory, mail, calendar, updater, tray) is faked; nothing here starts a real helper process."""

from __future__ import annotations

import json
import sys
import threading
import time
import types
from types import SimpleNamespace

import pytest

from alice.config import Config, alice_home, default_config_dict
from alice.core import service
from alice.core.modes import ModeManager
from alice.core.notify import Notifier
from alice.core.rules import RuleSet
from alice.core.schedule import ScheduledTask, TaskStore
from alice.core.service import Core
from alice.core.store import MODE_KEY, Store


class Mon:
    def __init__(self, procs=()):
        self.name = "m"
        self.processes = set(procs)

    def collect(self):
        return []


def make_core(tmp_path, monitors=None, run_agent=None, **core_cfg):
    cfg = Config(default_config_dict())
    cfg.data["core"]["quiet_hours"] = ""
    cfg.data["core"].update(core_cfg)
    st = Store(":memory:")
    sent: list = []
    mm = ModeManager()
    n = Notifier(st, lambda: mm.policy, desktop=False)
    n.channels.append(lambda note, pol: sent.append(note))
    core = Core(cfg, store=st, monitors=monitors if monitors is not None else [Mon()], notifier=n,
                rules=RuleSet(tmp_path / "rules.json"), tasks=TaskStore(tmp_path / "tasks.json"), run_agent=run_agent)
    return core, sent


def titles(core):
    return [e.title for e in core.store.events(limit=50)]


def boom(*a, **kw):
    raise RuntimeError("boom")


# ------------------------------------------------------------------ calendar
def test_calendar_followups_without_a_connected_calendar_adds_nothing(monkeypatch):
    from alice.connect import manifest

    monkeypatch.setattr(manifest, "discover", lambda cfg: ({},))
    assert service.calendar_followups(None, None) == 0


def test_calendar_followups_skips_an_event_with_an_unreadable_date(monkeypatch):
    from alice.connect import manifest, runner

    m = SimpleNamespace(actions={"upcoming": "list"})
    monkeypatch.setattr(manifest, "discover", lambda cfg: ({"google_calendar": m},))
    monkeypatch.setattr(runner, "ready", lambda m: (True, ""))
    monkeypatch.setattr(runner, "call", lambda *a, **k: {"items": [
        {"summary": "Final sınavı", "start": {"date": "next friday"}},
        {"summary": "Final exam", "start": {"date": "2026-12-14"}}]})
    added = []
    mem = SimpleNamespace(add_followup=lambda text, due, kind: added.append((text, kind)))
    assert service.calendar_followups(mem, None) == 1
    assert added == [("Ask how 'Final exam' on the calendar (14.12) went.", "ask")]


# ------------------------------------------------------------------ tick
def test_tick_survives_a_monitor_whose_failure_cannot_even_be_logged(tmp_path):
    class Broken:
        processes: set = set()

        @property
        def name(self):
            raise RuntimeError("no name either")

        def collect(self):
            raise OSError("sensor gone")

    core, _ = make_core(tmp_path, monitors=[Broken()])
    core.tick(now=time.time())
    assert core.store.last(MODE_KEY) is not None  # the tick went on to the mode and the state file
    assert service.read_state()["running"] is True


def test_tick_logs_each_failing_watcher_and_goes_on(tmp_path, monkeypatch):
    core, _ = make_core(tmp_path)
    core.game_health = SimpleNamespace(check=boom)
    core.greeter = SimpleNamespace(tick=boom)
    core.kairos = SimpleNamespace(tick=boom)
    monkeypatch.setattr(core.store, "prune", boom)
    core.tick(now=time.time())
    t = titles(core)
    for title in ("game health check failed", "greeting failed", "KAIROS failed", "pruning old data failed"):
        assert title in t
    assert service.read_state()["running"] is True


def test_prime_starts_even_when_label_repair_and_process_scan_fail(tmp_path, monkeypatch):
    from alice import sandbox

    core, _ = make_core(tmp_path)
    monkeypatch.setattr(sandbox, "repair_old_labels", boom)
    monkeypatch.setattr(core.pc, "_procs", boom)
    service.state_path().unlink(missing_ok=True)
    core.prime()
    assert json.loads(service.state_path().read_text(encoding="utf-8"))["mode"] == core.modes.current


def test_update_mode_survives_hud_and_quiet_game_errors_and_logs_quiet_game_news(tmp_path, monkeypatch):
    from alice.hud import views

    core, _ = make_core(tmp_path, monitors=[Mon(procs={"DCS.exe"})])
    monkeypatch.setattr(views, "game_context", boom)
    said = []
    core.quiet_game = SimpleNamespace(mode=lambda mode: said.append(mode) or "notifications muted")
    core._update_mode(1000.0)
    assert said == ["flight"] and "notifications muted" in titles(core)
    core.modes.forced = None
    core.monitors = [Mon()]
    core.quiet_game = SimpleNamespace(mode=boom)
    core._update_mode(2000.0)  # back from the game: the balloon restore fails, the mode still changes
    assert core.modes.current != "flight"


# ------------------------------------------------------------------ memory job
def test_maybe_memory_starts_one_job_at_a_time(tmp_path, monkeypatch):
    core, _ = make_core(tmp_path)
    core.memory_every = 1.0
    core._last_memory = -1e9
    ran, gate = [], threading.Event()
    core.memory_job = lambda: (ran.append(1), gate.wait(5))
    core._maybe_memory()
    first = core._memory_thread
    assert first is not None and first.name == "alice-core-memory"
    core._last_memory = -1e9
    core._maybe_memory()  # the first one is still running: no second job
    assert core._memory_thread is first
    gate.set()
    first.join(5)
    assert ran == [1]


def test_router_is_made_once_and_memory_falls_back_to_none(tmp_path, monkeypatch):
    import alice.memory as memory
    from alice.providers import router

    made = []
    monkeypatch.setattr(router, "Router", lambda cfg, background=False: made.append(background) or object())
    core, _ = make_core(tmp_path)
    assert core.router() is core.router() and made == [True]
    monkeypatch.setattr(memory, "shared_memory", lambda cfg, r: ("mem", r))
    assert core._memory() == ("mem", core.router())
    monkeypatch.setattr(memory, "shared_memory", boom)
    assert core._memory() is None


def test_memory_job_without_memory_does_nothing(tmp_path):
    core, _ = make_core(tmp_path)
    core._memory = lambda: None
    core._send_reminders = boom
    core.memory_job()
    assert titles(core) == []


def test_latency_mail_and_health_reports(tmp_path, monkeypatch):
    from alice import health_report
    from alice.tools import gmail
    from alice.voice import latency

    core, sent = make_core(tmp_path)
    monkeypatch.setattr(latency, "weekly_report", lambda: "")
    core._latency_report()
    assert titles(core) == []
    monkeypatch.setattr(latency, "weekly_report", lambda: "median 0.8 s")
    core._latency_report()
    assert core.store.events(limit=1)[0].body == "median 0.8 s"

    monkeypatch.setattr(gmail, "new_important", lambda cfg: [])
    core._important_mail()
    monkeypatch.setattr(gmail, "new_important", lambda cfg: ["a", "b", "c", "d"])
    core._important_mail()
    assert [(n.title, n.body) for n in sent] == [("4 new important e-mails", "a; b; c")]

    monkeypatch.setattr(health_report, "report", lambda cfg, store, send: send("Disk almost full", "C: 97%"))
    core._health_report()
    assert sent[-1].title == "Disk almost full" and sent[-1].severity == "warn"


def test_weekly_and_mail_dates_send_through_the_notifier(tmp_path, monkeypatch):
    from alice.extras import mailwatch, weekly
    from alice.tools import gmail

    core, sent = make_core(tmp_path)
    core._router = "router"
    monkeypatch.setattr(weekly, "maybe_send", lambda store, mem, router, send: send("Your week", router))
    core._weekly("mem")
    assert (sent[-1].title, sent[-1].body, sent[-1].emotion) == ("Your week", "router", "cheerful")

    scans = []
    monkeypatch.setattr(mailwatch, "scan", lambda cfg, router, mem, notify: scans.append(mem) or notify("Dates", "2"))
    monkeypatch.setattr(gmail, "accounts", lambda: [])
    core._mail_dates("mem")
    assert scans == []
    monkeypatch.setattr(gmail, "accounts", lambda: ["me@example.com"])
    core.cfg.data["gmail"] = {"extract_dates": False}
    core._mail_dates("mem")
    assert scans == []
    core.cfg.data["gmail"] = {}
    core._mail_dates("mem")
    assert scans == ["mem"] and sent[-1].title == "Dates"


def test_processes_merges_every_monitor(tmp_path):
    core, _ = make_core(tmp_path, monitors=[Mon(procs={"a.exe"}), Mon(procs={"b.exe"}), object()])
    assert core._processes() == {"a.exe", "b.exe"}


def test_step_error_survives_an_unwritable_log_and_a_broken_store(tmp_path, monkeypatch):
    core, _ = make_core(tmp_path)
    (alice_home() / "step-errors.json").mkdir(parents=True)  # neither readable nor writable as a file
    core._step_error("rules", ValueError("bad"))
    assert titles(core) == ["rules failed"]
    monkeypatch.setattr(core.store, "add_event", boom)
    core._step_error("tasks", ValueError("bad"))  # must not raise


# ------------------------------------------------------------------ PR watch
def test_prwatch_sends_notifications_and_logs_a_failing_check(tmp_path, monkeypatch):
    from alice import prwatch

    store = tmp_path / "prwatch.json"
    store.write_text("[]", encoding="utf-8")
    monkeypatch.setattr(prwatch, "store_path", lambda: store)
    monkeypatch.setattr(prwatch, "load", lambda: [object()])

    def check_all(cfg, notify, deliver=None):
        notify("PR #12 merged", "all checks green")
        yield "checked #12"
        raise ConnectionError("offline")

    monkeypatch.setattr(prwatch, "check_all", check_all)
    core, sent = make_core(tmp_path)
    core._maybe_prwatch(5000)
    core._prwatch_thread.join(5)
    assert [(n.title, n.topic) for n in sent] == [("PR #12 merged", "github")]
    t = titles(core)
    assert "PR watch failed" in t and any(e.body == "checked #12" for e in core.store.events(kind="info"))


# ------------------------------------------------------------------ update
def test_restart_waits_for_idle_then_restarts(tmp_path, monkeypatch):
    from alice import updater

    restarts = []
    monkeypatch.setattr(updater, "settings", lambda cfg: {"mode": "auto"})
    core, _ = make_core(tmp_path)
    core.restart = lambda: restarts.append(1)
    core.restart_pending = True
    core.running_tasks.add("t1")
    core._maybe_update(1e12)
    assert restarts == []
    core.running_tasks.clear()
    core.busy_hook = lambda: True
    core._maybe_update(1e12)
    assert restarts == []
    core.busy_hook = lambda: False
    core._maybe_update(1e12)
    assert restarts == [1]


def test_update_check_waits_while_the_previous_one_still_runs(tmp_path, monkeypatch):
    from alice import updater

    monkeypatch.setattr(updater, "settings", lambda cfg: {"mode": "auto"})
    core, _ = make_core(tmp_path)
    running = SimpleNamespace(is_alive=lambda: True)
    core._update_thread = running
    core._last_update_check = 0.0
    core._maybe_update(1e12)
    assert core._update_thread is running and core._last_update_check == 0.0


def test_update_job_logs_a_failing_check(tmp_path, monkeypatch):
    from alice import updater

    monkeypatch.setattr(updater, "check", boom)
    core, _ = make_core(tmp_path)
    core.update_job()
    ev = core.store.events(limit=1)[0]
    assert ev.title == "update check failed" and "boom" in ev.body and not core.restart_pending


# ------------------------------------------------------------------ scheduled tasks
def test_run_due_frees_the_task_when_marking_it_fails(tmp_path, monkeypatch):
    core, _ = make_core(tmp_path, run_agent=lambda p: "ok")
    task = ScheduledTask(cron="* * * * *", prompt="say hi")
    monkeypatch.setattr(core.tasks, "due", lambda now: [(task, False)])
    monkeypatch.setattr(core.tasks, "mark_run", lambda *a: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(OSError):
        core._run_due(1000.0)
    assert task.id not in core.running_tasks  # otherwise it would never run again


def test_run_task_starts_a_project_through_the_app(tmp_path, monkeypatch):
    core, sent = make_core(tmp_path, run_agent=boom)
    core.project_starter = lambda d: "p1"
    seen = []
    monkeypatch.setattr("alice.core.schedule.start_project", lambda task, starter: seen.append(starter({})) or "project p1 started")
    task = ScheduledTask(cron="* * * * *", prompt="", project="Nightly", description="nightly build")
    core.tasks.add(task)
    core.running_tasks.add(task.id)
    core._run_task(task, late=False)
    assert seen == ["p1"] and sent[-1].title == "Task: nightly build" and sent[-1].body == "project p1 started"
    assert task.id not in core.running_tasks


# ------------------------------------------------------------------ main loop
def test_run_forever_survives_a_tick_whose_error_cannot_be_logged(tmp_path, monkeypatch, capsys):
    import alice.core.clipwatch as clipwatch

    monkeypatch.setattr(clipwatch, "ClipWatch", boom)  # no pyperclip: no clipboard history, the core still runs
    core, _ = make_core(tmp_path, interval=1)
    real_add = core.store.add_event

    def add_event(kind, title, *a, **kw):
        if title == "core tick failed":
            raise RuntimeError("database is locked")
        return real_add(kind, title, *a, **kw)

    def tick():
        core.stop()
        raise ValueError("tick broke")

    monkeypatch.setattr(core.store, "add_event", add_event)
    core.tick = tick
    service.state_path().unlink(missing_ok=True)  # the failed tick never wrote one: the unlink at the end must not fail
    core.run_forever()
    assert "ValueError: tick broke" in capsys.readouterr().err
    assert titles(core)[:2] == ["Core stopped", "Core started"] and core.store.last(MODE_KEY)[2] == "off"


def test_release_lock_of_without_a_lock_file_is_quiet():
    (alice_home() / "core.pid").unlink(missing_ok=True)
    service.release_lock_of(12345)


# ------------------------------------------------------------------ tray
class FakeItem:
    def __init__(self, text, action, **kw):
        self.text, self.action, self.kw = text, action, kw


class FakeMenu:
    def __init__(self, *items):
        self.items = list(items)


class FakeIcon:
    made: list = []

    def __init__(self, name, image, title, menu):
        self.image, self.menu, self.stopped = image, menu, 0
        FakeIcon.made.append(self)

    def run(self):
        pass

    def stop(self):
        self.stopped += 1


@pytest.fixture
def tray(monkeypatch):
    FakeIcon.made = []
    pystray = types.ModuleType("pystray")
    pystray.Menu, pystray.MenuItem, pystray.Icon = FakeMenu, FakeItem, FakeIcon
    pil = types.ModuleType("PIL")
    pil.Image = SimpleNamespace(open=lambda p: ("open", p.name), new=lambda mode, size, color: ("new", size))
    monkeypatch.setitem(sys.modules, "pystray", pystray)
    monkeypatch.setitem(sys.modules, "PIL", pil)
    return FakeIcon.made


def test_run_tray_builds_the_menu_and_runs_the_core_beside_the_icon(tmp_path, monkeypatch, tray):
    import subprocess

    core, _ = make_core(tmp_path)
    ran = threading.Event()
    core.run_forever = ran.set
    assert service.run_tray(core) is True
    assert ran.wait(5)
    icon = tray[0]
    assert icon.image == ("open", "icon.png")
    for _ in range(50):  # the loop thread stops the icon when run_forever returns
        if icon.stopped:
            break
        ran.wait(0.05)
    assert icon.stopped == 1
    mode_item, open_item, pin_item, quit_item = icon.menu.items
    assert mode_item.text(None).startswith("Mode: ") and open_item.kw == {"default": True}

    auto, *modes = pin_item.action.items
    flight = next(i for i in modes if i.text == "Flight")
    flight.action(icon, flight)
    assert core.modes.forced == "flight" and service.force_path().read_text(encoding="utf-8") == "flight"
    assert flight.kw["checked"](flight) is True and auto.kw["checked"](auto) is False
    auto.action(icon, auto)
    assert core.modes.forced is None and not service.force_path().exists()

    started = []
    monkeypatch.setattr(subprocess, "Popen", lambda args: started.append(args[1:]))
    open_item.action(icon, open_item)
    assert started == [["-m", "alice", "app"]]

    quit_item.action(icon, quit_item)
    assert core.stop_event.is_set() and icon.stopped == 2 and "The core was closed from the tray" in titles(core)
    monkeypatch.setattr(core.store, "add_event", boom)
    quit_item.action(icon, quit_item)  # a locked database must not keep the tray from closing
    assert icon.stopped == 3


def test_run_tray_draws_a_plain_icon_when_the_picture_is_missing(tmp_path, monkeypatch, tray):
    core, _ = make_core(tmp_path)
    core.run_forever = lambda: None
    monkeypatch.setattr(service, "__file__", str(tmp_path / "core" / "service.py"))
    assert service.run_tray(core) is True
    assert tray[0].image == ("new", (64, 64))


# ------------------------------------------------------------------ core log
def test_core_log_rotates_past_two_megabytes_and_gives_up_quietly():
    log = alice_home() / "core.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    with open(log, "wb") as f:
        f.truncate(2_000_001)
    opened = service._open_core_log()
    assert opened is not None
    opened.close()
    assert (alice_home() / "core.log.1").stat().st_size == 2_000_001 and log.stat().st_size == 0
    log.unlink()
    log.mkdir()
    opened = service._open_core_log()
    if opened is not None:  # only on failure: keep the file handle from leaking into later tests
        opened.close()
    assert opened is None


def test_enable_crash_log_without_a_usable_stderr(monkeypatch):
    import faulthandler

    monkeypatch.setattr(faulthandler, "enable", lambda f, all_threads=False: None)
    monkeypatch.setattr(service, "_crash_file", None)
    alice_home().mkdir(parents=True, exist_ok=True)

    class Dead:
        def write(self, s):
            raise ValueError("I/O operation on closed file")

        def flush(self):
            raise ValueError("I/O operation on closed file")

    monkeypatch.setattr(sys, "stderr", Dead())
    service.enable_crash_log()
    f = service._crash_file
    assert f is not None and "core started" in (alice_home() / "core-crash.log").read_text(encoding="utf-8")
    f.close()
