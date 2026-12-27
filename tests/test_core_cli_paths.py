"""alice/core/cli.py: the core's start-up branches and the helper starters, without starting any real helper."""

from __future__ import annotations

import io
import threading
from types import SimpleNamespace

import pytest
from rich.console import Console

from alice import runtime, updater
from alice.config import Config, default_config_dict
from alice.core import cli as core_cli
from alice.core import service
from alice.core.store import Store


@pytest.fixture
def out(monkeypatch):
    buf = io.StringIO()
    monkeypatch.setattr(core_cli, "console", Console(file=buf, width=200, highlight=False, color_system=None))
    return buf.getvalue


class _Core:
    def __init__(self, cfg=None, decider=None, run_agent=None):
        self.store = Store(":memory:")
        self.interval = 15.0
        self.calls: list[str] = []
        self.greeter = SimpleNamespace(voice=None)
        self.notifier = SimpleNamespace(send=lambda n: self.calls.append(f"notify:{n.title}"))
        self.modes = SimpleNamespace(current="normal")
        self.stop_event = threading.Event()

    def prime(self):
        self.calls.append("prime")

    def run_forever(self):
        self.calls.append("forever")
        raise KeyboardInterrupt

    def stop(self):
        self.calls.append("stop")
        self.stop_event.set()


@pytest.fixture
def core_run(monkeypatch):
    """`alice core run` with the core, its lock and every helper faked; returns the cores made and the lock calls."""
    from alice import decider, deps

    made: list[_Core] = []
    lock: list[str] = []

    def make(*a, **kw):
        made.append(_Core(*a, **kw))
        return made[-1]

    monkeypatch.setattr(service, "Core", make)
    monkeypatch.setattr(service, "make_agent_runner", lambda cfg: (lambda p: p))
    monkeypatch.setattr(service, "acquire_lock", lambda: lock.append("acquire") or True)
    monkeypatch.setattr(service, "release_lock", lambda: lock.append("release"))
    monkeypatch.setattr(service, "enable_crash_log", lambda: None)
    monkeypatch.setattr(decider.Decider, "from_config", staticmethod(lambda cfg, router, **kw: None))
    monkeypatch.setattr(runtime, "redirect_core", lambda argv: False)
    monkeypatch.setattr(updater, "boot_check", lambda: "")
    monkeypatch.setattr(updater, "mark_running", lambda: "")
    monkeypatch.setattr(updater, "watch_health", lambda: None)
    monkeypatch.setattr(deps, "heal_in_background", lambda log: None)
    monkeypatch.setattr(core_cli, "announce_update", lambda core, upd: None)
    monkeypatch.setattr(core_cli, "_start_browser_ext", lambda cfg: None)
    for name in ("voice", "sims", "phone", "quick", "app", "hud", "timeline"):
        monkeypatch.setattr(core_cli, f"_start_{name}", lambda *a, **kw: None)
    # Global double-Esc listener (#1378): core_cmd("run") registers it for real. Never touch the OS keyboard hook in a
    # unit test: where it cannot be registered (macOS/CI, no accessibility permission) the process-wide switch keeps a
    # "problem" that blocks live mode for every test that runs after this one in the same worker.
    from alice.safety import killswitch

    monkeypatch.setattr(killswitch.global_kill_switch, "start_global_listener", lambda *a, **k: True)
    monkeypatch.setattr(killswitch.global_kill_switch, "stop_global_listener", lambda *a, **k: None)
    return made, lock


def test_run_started_from_another_python_hands_over_and_takes_no_lock(monkeypatch, core_run):
    made, lock = core_run
    monkeypatch.setattr(runtime, "redirect_core", lambda argv: True)
    assert core_cli.core_cmd(["run"]) == 0
    assert made == [] and lock == []


def test_run_after_a_rollback_releases_the_lock_and_restarts(monkeypatch, core_run):
    made, lock = core_run
    monkeypatch.setattr(updater, "boot_check", lambda: "rolled")
    restarts = []

    def restart(env=None):
        restarts.append(env)
        raise SystemExit(0)  # the real one never returns

    monkeypatch.setattr(updater, "restart", restart)
    with pytest.raises(SystemExit):
        core_cli.core_cmd(["run"])
    assert lock == ["acquire", "release"] and restarts == [{"ALICE_RESTARTED": "1"}] and made == []


def test_run_publishes_the_app_again_when_the_phone_starts_and_stops_the_timeline(monkeypatch, core_run, out):
    from alice.config import init_home, set_config_value

    made, lock = core_run
    init_home()
    set_config_value("phone", "enabled", True)
    set_config_value("timeline", "enabled", True)
    log: list[str] = []
    host = SimpleNamespace(state=object(), publish=lambda: log.append("publish"), stop=lambda: log.append("app"))
    monkeypatch.setattr(core_cli, "_start_app", lambda cfg, core: host)
    monkeypatch.setattr(core_cli, "_start_phone", lambda cfg, core, shared: SimpleNamespace(
        stop=lambda: log.append("phone"), shared=shared))
    monkeypatch.setattr(core_cli, "_start_timeline", lambda cfg, core: SimpleNamespace(stop=lambda: log.append("tl")))
    assert core_cli.core_cmd(["run"]) == 0
    assert log == ["publish", "app", "tl", "phone"]
    assert made[0].calls == ["prime", "forever", "stop"] and lock[-1] == "release"


def test_start_sims_hands_the_core_store_notifier_and_processes_to_the_hub(monkeypatch):
    from alice.sims import hub

    seen = {}

    class Hub:
        def __init__(self, cfg, store, notifier, processes=set, show=None):
            seen.update(cfg=cfg, store=store, notifier=notifier, procs=processes(), show=show)

        def start(self):
            return "started"

    monkeypatch.setattr(hub, "SimHub", Hub)
    core = SimpleNamespace(store="store", notifier="notifier", pc=SimpleNamespace(processes={"dcs.exe"}))
    cfg = Config(default_config_dict())
    cfg.data["sims"] = {"dcs": {"enabled": True}}
    assert core_cli._start_sims(cfg, core, show=print) == "started"
    assert seen == {"cfg": {"dcs": {"enabled": True}}, "store": "store", "notifier": "notifier",
                    "procs": {"dcs.exe"}, "show": print}


def test_browser_ext_hub_is_skipped_on_port_zero_and_survives_a_failing_start(monkeypatch):
    from alice.tools import browser_ext

    started = []

    def start_hub(port, allowed_ids=()):
        started.append((port, tuple(allowed_ids)))
        raise OSError("address in use")

    monkeypatch.setattr(browser_ext, "start_hub", start_hub)
    cfg = Config(default_config_dict())
    cfg.data.setdefault("agent", {})["browser_ext_port"] = 0
    core_cli._start_browser_ext(cfg)
    assert started == []
    cfg.data["agent"].update(browser_ext_port=9341, browser_ext_ids=["abc"])
    core_cli._start_browser_ext(cfg)  # the error is swallowed: the core runs on without the extension
    assert started == [(9341, ("abc",))]


def test_start_timeline_starts_the_recorder_or_logs_why_it_could_not(monkeypatch):
    import alice.timeline as timeline

    modes = []

    class Recorder:
        def __init__(self, tl, cfg, mode):
            modes.append(mode())
            self.cfg = cfg

        def start(self):
            return self

    monkeypatch.setattr(timeline, "Timeline", lambda: "tl")
    monkeypatch.setattr(timeline, "recording_supported", lambda: True)
    monkeypatch.setattr(timeline, "Recorder", Recorder)
    core = SimpleNamespace(store=Store(":memory:"), modes=SimpleNamespace(current="flight"))
    cfg = Config(default_config_dict())
    cfg.data["timeline"] = {"enabled": True}
    rec = core_cli._start_timeline(cfg, core)
    assert isinstance(rec, Recorder) and rec.cfg == {"enabled": True} and modes == ["flight"]

    def broken():
        raise RuntimeError("no key" * 100)

    monkeypatch.setattr(timeline, "Timeline", broken)
    assert core_cli._start_timeline(cfg, core) is None
    ev = core.store.events(limit=1)[0]
    assert ev.title == "Timeline did not start" and ev.severity == "warn" and len(ev.body) == 200


def test_start_timeline_reports_that_recording_needs_windows(monkeypatch):
    import alice.timeline as timeline

    monkeypatch.setattr(timeline, "recording_supported", lambda: False)
    core = SimpleNamespace(store=Store(":memory:"), modes=SimpleNamespace(current="normal"))
    cfg = Config(default_config_dict())

    assert core_cli._start_timeline(cfg, core) is None
    ev = core.store.events(limit=1)[0]
    assert ev.title == "Timeline recording is unavailable" and "Windows" in ev.body


def test_start_quick_stops_the_bar_when_its_shortcuts_cannot_start(monkeypatch):
    import alice.app.quick as quick

    stopped = []

    class Bar:
        def __init__(self, cfg, state=None):
            pass

        def start_hotkeys(self):
            return False

        def stop(self):
            stopped.append(True)

    monkeypatch.setattr(quick, "QuickBar", Bar)
    monkeypatch.setattr("alice.hotkeys.IS_WIN", False)
    monkeypatch.setattr("alice.hotkeys.pynput_problem", lambda: "")
    monkeypatch.setattr("alice.hotkeys.wayland_session", lambda: False)
    assert core_cli._start_quick(None) is None and stopped == [True]
    monkeypatch.setattr("alice.hotkeys.wayland_session", lambda: True)  # Wayland: kept for `alice quick --open`
    assert isinstance(core_cli._start_quick(None), Bar) and stopped == [True]


def test_announce_update_reports_a_rollback(monkeypatch):
    sent = []
    core = SimpleNamespace(notifier=SimpleNamespace(send=sent.append))
    upd = SimpleNamespace(app_running=lambda: False, consume_rollback=lambda who: {"reason": "3 starts crashed"},
                          consume_announcement=lambda who: None)
    core_cli.announce_update(core, upd)
    assert len(sent) == 1 and sent[0].title == "ALICE update rolled back" and sent[0].severity == "warn"
    assert "3 starts crashed" in sent[0].body



@pytest.mark.parametrize("stopped", [True, False])
def test_run_marks_a_normal_end_only_when_the_core_was_asked_to_stop(monkeypatch, core_run, stopped):
    ended = []
    monkeypatch.setattr(service, "mark_ended", lambda: ended.append(1))
    if not stopped:  # the tray's loop died of an error: the tray closes and `run` leaves the usual way
        monkeypatch.setattr(_Core, "run_forever", lambda self: None)

    assert core_cli.core_cmd(["run"]) == 0

    assert bool(ended) is stopped
