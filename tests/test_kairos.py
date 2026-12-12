"""KAIROS: a background watch that wakes at intervals it chooses itself."""

from __future__ import annotations

from datetime import datetime

from alice import kairos
from alice.core.modes import Policy
from alice.tools.base import ToolContext
from tests.conftest import make_config


def cfg(**k):
    c = make_config({"brain": ["a:m"]})
    c.data["kairos"] = {"enabled": True, "quiet_hours": "", **k}
    return c


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


def noon():
    return datetime(2026, 11, 13, 12, 0).timestamp()


def make(tmp_path, runner, c=None, policy=None, **kw):
    clock = Clock(noon())
    k = kairos.Kairos(c or cfg(), runner=runner, clock=clock, idle=lambda: 30.0,
                      policy=lambda: policy, path=tmp_path / "k.json", **kw)
    return k, clock


def run_sync(k):
    """Wait for the tick() thread."""
    started = k.tick()
    if started:
        k._thread.join(5)
    return started


def test_first_tick_schedules_then_wakes_and_respects_chosen_sleep(tmp_path):
    prompts = []
    k, clock = make(tmp_path, lambda p: (prompts.append(p) or "sessiz", (45, "sakin")))
    assert not run_sync(k)  # first start: scheduled for a bit later
    st = kairos.load_state(tmp_path / "k.json")
    assert st["next"] == clock.t + 10 * 60
    clock.t = st["next"]
    assert run_sync(k) and prompts and "kairos_sleep" in prompts[0]
    st = kairos.load_state(tmp_path / "k.json")
    assert st["next"] == clock.t + 45 * 60 and st["wakes"] == 1
    assert st["history"][-1]["summary"] == "sessiz"
    assert not run_sync(k)  # its time has not come


def test_sleep_is_clamped_and_default_when_not_chosen(tmp_path):
    k, clock = make(tmp_path, lambda p: ("bildirim gönderdim", (2, "")))
    kairos.save_state({"next": clock.t}, tmp_path / "k.json")
    run_sync(k)
    assert kairos.load_state(tmp_path / "k.json")["next"] == clock.t + 20 * 60  # at least 20
    k.runner = lambda p: ("sessiz", None)
    clock.t += 3600
    kairos.save_state({**kairos.load_state(tmp_path / "k.json"), "next": clock.t}, tmp_path / "k.json")
    run_sync(k)
    assert kairos.load_state(tmp_path / "k.json")["next"] == clock.t + 130 * 60  # (20+240)/2


def test_blocked_by_mode_quiet_hours_and_daily_limit(tmp_path):
    called = []
    k, clock = make(tmp_path, lambda p: (called.append(1) or "x", None), policy=Policy("flight", "warn"))
    kairos.save_state({"next": clock.t}, tmp_path / "k.json")
    assert not run_sync(k) and not called
    assert kairos.load_state(tmp_path / "k.json")["skipped"].startswith("mode:")
    # quiet hours
    k2, c2 = make(tmp_path / "b", lambda p: (called.append(1) or "x", None), c=cfg(quiet_hours="11:00-13:00"))
    (tmp_path / "b").mkdir()
    kairos.save_state({"next": c2.t}, tmp_path / "b" / "k.json")
    assert not run_sync(k2) and not called
    # daily limit
    k3, c3 = make(tmp_path / "c", lambda p: (called.append(1) or "x", None), c=cfg(daily_wakes=2))
    (tmp_path / "c").mkdir()
    kairos.save_state({"next": c3.t, "day": "2026-11-13", "wakes": 2}, tmp_path / "c" / "k.json")
    assert not run_sync(k3) and not called
    assert kairos.load_state(tmp_path / "c" / "k.json")["next"] > c3.t + 12 * 3600  # tomorrow morning
    assert kairos.load_state(tmp_path / "c" / "k.json")["skipped"] == "daily_limit"  # a code, shown translated


def test_forced_wake_ignores_gates_and_disabled_state_wins(tmp_path):
    called = []
    k, clock = make(tmp_path, lambda p: (called.append(1) or "sessiz", None), policy=Policy("flight", "warn"))
    kairos.save_state({"next": clock.t + 9999}, tmp_path / "k.json")
    kairos.request_wake(tmp_path / "k.json")
    clock.t = kairos.load_state(tmp_path / "k.json")["next"]
    assert run_sync(k) and called
    kairos.save_state({**kairos.load_state(tmp_path / "k.json"), "enabled": False, "next": 0}, tmp_path / "k.json")
    assert not k.tick()  # the off switch in the state file overrides the config


def test_runner_error_does_not_break_and_events_logged(tmp_path):
    class Store:
        def __init__(self):
            self.rows = []

        def add_event(self, *a, **kw):
            self.rows.append((a, kw))

        def events(self, since=None, limit=50):
            return []

    store = Store()

    def boom(p):
        raise RuntimeError("model yok")

    k, clock = make(tmp_path, boom, store=store)
    kairos.save_state({"next": clock.t}, tmp_path / "k.json")
    run_sync(k)
    st = kairos.load_state(tmp_path / "k.json")
    assert st["history"][-1]["summary"].startswith("hata") and st["next"] > clock.t
    assert store.rows and store.rows[-1][1]["topic"] == "kairos"


def test_context_has_followups_and_history(tmp_path):
    class F:
        def __init__(self, text, due, kind="ask"):
            self.text, self.due, self.kind = text, due, kind

    class Mem:
        class notes:
            @staticmethod
            def logs_since(ts):
                return "- 10:00 testler yazıldı"

        def due_followups(self, now):
            return [F("Sınav nasıl geçti?", now - 60)]

        def followups(self):
            return [F("Diş randevusu", noon() + 3600, "remind")]

    k, clock = make(tmp_path, lambda p: ("", None), memory=lambda: Mem())
    text = k.context(clock.t, {"history": [{"ts": clock.t - 3600, "summary": "sessiz"}]})
    assert "Sınav nasıl geçti?" in text and "Diş randevusu" in text and "testler yazıldı" in text
    assert "Your previous wake-ups" in text and "at the computer" in text


def test_sleep_tool_records_choice():
    ctx = ToolContext(cwd=".", config=cfg())
    kairos.KairosSleep().run(ctx, minutes=90, reason="akşam sakin")
    assert ctx.state["kairos_sleep"] == (90, "akşam sakin")


def test_tool_on_off_and_status(tmp_path):
    from alice.tools.companions import Kairos as Tool

    c = cfg(enabled=False)
    ctx = ToolContext(cwd=tmp_path, config=c)
    assert "off" in Tool().run(ctx, "status").text
    Tool().run(ctx, "on")
    assert kairos.is_enabled(c) and "on" in Tool().run(ctx, "status").text


def test_concurrent_state_writes_do_not_fail_or_leave_temp_files(tmp_path):
    import threading

    p = tmp_path / "kairos.json"
    errors = []

    def work(i):
        for n in range(30):
            try:
                kairos.save_state({"writer": i, "n": n}, p)
            except Exception as e:  # noqa: BLE001
                errors.append(e)

    threads = [threading.Thread(target=work, args=(i,)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    # One of the writers sharing "kairos.tmp" got a FileNotFoundError.
    assert errors == [] and kairos.load_state(p)["n"] == 29
    assert [x.name for x in tmp_path.iterdir()] == ["kairos.json"]


def test_blocked_reasons_and_until_tomorrow(tmp_path):
    k_ok, clock = make(tmp_path / "ok", lambda p: ("sessiz", None))
    assert k_ok._blocked(kairos.settings(k_ok.cfg), {}, clock.t) == ""

    k_quiet, c_quiet = make(tmp_path / "q", lambda p: ("sessiz", None), c=cfg(quiet_hours="11:00-13:00"))
    assert k_quiet._blocked(kairos.settings(k_quiet.cfg), {}, c_quiet.t) == "quiet_hours"

    k_mode, c_mode = make(tmp_path / "m", lambda p: ("sessiz", None), policy=Policy("flight", "warn"))
    assert k_mode._blocked(kairos.settings(k_mode.cfg), {}, c_mode.t) == "mode:flight"

    today = datetime.fromtimestamp(clock.t).strftime("%Y-%m-%d")
    k_limit, c_limit = make(tmp_path / "l", lambda p: ("sessiz", None), c=cfg(daily_wakes=3))
    assert k_limit._blocked(kairos.settings(k_limit.cfg), {"day": today, "wakes": 3}, c_limit.t) == "daily_limit"

    early = datetime(2026, 11, 13, 6, 0).timestamp()
    assert kairos.Kairos._until_tomorrow(early) == 90 * 60
    after = datetime(2026, 11, 13, 12, 0).timestamp()
    assert kairos.Kairos._until_tomorrow(after) == 19.5 * 3600


def test_tick_postpones_30_minutes_when_blocked_by_mode(tmp_path):
    called = []
    k, clock = make(tmp_path, lambda p: (called.append(1) or "x", None), policy=Policy("flight", "warn"))
    kairos.save_state({"next": clock.t}, tmp_path / "k.json")
    assert not run_sync(k) and not called
    st = kairos.load_state(tmp_path / "k.json")
    assert st["next"] == clock.t + 30 * 60
    assert st["skipped"].startswith("mode:")


def test_context_handles_failing_idle_and_memory(tmp_path):
    def bad_idle():
        raise RuntimeError("no display")

    class BadNotes:
        @staticmethod
        def logs_since(ts):
            raise RuntimeError("log unreadable")

    class BadMem:
        notes = BadNotes()

        def due_followups(self, now):
            raise RuntimeError("db locked")

    k, clock = make(tmp_path, lambda p: ("", None), memory=lambda: BadMem(), policy=Policy("normal", "info"))
    k.idle = bad_idle
    text = k.context(clock.t, {})
    assert "Mode: normal" in text
    assert "User:" not in text


def test_save_state_retries_permission_error(tmp_path, monkeypatch):
    target = tmp_path / "kairos.json"
    real_replace = kairos.os.replace
    attempts = 0
    sleeps = []

    def flaky_replace(src, dst):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise PermissionError("busy")
        return real_replace(src, dst)

    monkeypatch.setattr(kairos.os, "replace", flaky_replace)
    monkeypatch.setattr(kairos.time, "sleep", sleeps.append)

    kairos.save_state({"ok": True}, target)
    assert attempts == 2
    assert sleeps == [0.05]
    assert kairos.load_state(target) == {"ok": True}
    assert [x.name for x in tmp_path.iterdir()] == ["kairos.json"]


# ------------------------------------------------------------------------------- remaining failure paths
def test_save_state_gives_up_after_five_permission_errors_and_leaves_no_temp_file(tmp_path, monkeypatch):
    def busy(src, dst):
        raise PermissionError("still busy")

    monkeypatch.setattr(kairos.os, "replace", busy)
    monkeypatch.setattr(kairos.time, "sleep", lambda s: None)
    import pytest

    with pytest.raises(PermissionError):
        kairos.save_state({"ok": True}, tmp_path / "kairos.json")
    assert list(tmp_path.iterdir()) == []


def test_save_state_raises_the_write_error_even_when_the_temp_file_cannot_be_removed(tmp_path, monkeypatch):
    def full(src, dst):
        raise OSError(28, "No space left on device")

    def stuck(path):
        raise OSError("in use")

    monkeypatch.setattr(kairos.os, "replace", full)
    monkeypatch.setattr(kairos.os, "unlink", stuck)
    import pytest

    with pytest.raises(OSError, match="No space left"):
        kairos.save_state({"ok": True}, tmp_path / "kairos.json")


def test_set_enabled_keeps_the_state_when_config_cannot_be_written(tmp_path, monkeypatch):
    def readonly(*a, **k):
        raise PermissionError("config.toml is read-only")

    monkeypatch.setattr("alice.config.set_config_value", readonly)
    path = tmp_path / "k.json"
    kairos.set_enabled(cfg(), True, path)
    st = kairos.load_state(path)
    assert st["enabled"] is True and st["next"] > 0


def test_tick_does_not_start_a_second_wake_while_one_runs(tmp_path):
    k, clock = make(tmp_path, lambda p: ("sessiz", None))
    kairos.save_state({"next": clock.t}, tmp_path / "k.json")

    class Running:
        @staticmethod
        def is_alive():
            return True

    k._thread = Running()
    assert k.tick() is False
    assert kairos.load_state(tmp_path / "k.json") == {"next": clock.t}  # nothing moved


def event(ts, title, body="", topic="", severity="info"):
    from alice.core.store import Event

    return Event(1, ts, "info", title, body, severity, topic, True)


def test_context_lists_events_since_the_last_wake_but_not_its_own(tmp_path):
    seen = {}

    class Store:
        def events(self, since=None, limit=50):
            seen["since"] = since
            return [event(noon() - 60, "CI red", "test (macos) failed " + "x" * 300, severity="warn"),
                    event(noon() - 30, "KAIROS", "sessiz", topic="kairos")]

    k, clock = make(tmp_path, lambda p: ("", None), store=Store())
    text = k.context(clock.t, {"last": clock.t - 600})
    assert seen["since"] == clock.t - 600
    assert "Events since the last wake-up:" in text and "[warn] CI red: test (macos) failed" in text
    assert "x" * 161 not in text  # the body is cut
    assert "KAIROS" not in text
    # No earlier wake-up: the last six hours.
    k.context(clock.t, {})
    assert seen["since"] == clock.t - 6 * 3600


def test_context_survives_a_failing_store_and_prwatch(tmp_path, monkeypatch):
    from alice import prwatch

    class Store:
        def events(self, since=None, limit=50):
            raise RuntimeError("database is locked")

    def broken():
        raise RuntimeError("prwatch.json unreadable")

    monkeypatch.setattr(prwatch, "store_path", broken)
    k, clock = make(tmp_path, lambda p: ("", None), store=Store())
    assert k.context(clock.t, {}) == "User: at the computer"


def test_context_shows_watched_prs(tmp_path, monkeypatch):
    from alice import prwatch

    monkeypatch.setattr(prwatch, "store_path", lambda: tmp_path)  # exists
    monkeypatch.setattr(prwatch, "load", lambda: ["o/r#5"])
    monkeypatch.setattr(prwatch, "describe", lambda: "o/r#5 [F] CI green")
    k, clock = make(tmp_path, lambda p: ("", None))
    assert "Watched PRs:\no/r#5 [F] CI green" in k.context(clock.t, {})


def test_a_failing_event_store_does_not_lose_the_wake_up(tmp_path):
    class Store:
        def add_event(self, *a, **k):
            raise RuntimeError("database is locked")

        def events(self, since=None, limit=50):
            return []

    k, clock = make(tmp_path, lambda p: ("PR #5 turned red, notified", (60, "busy")), store=Store())
    kairos.save_state({"next": clock.t}, tmp_path / "k.json")
    assert run_sync(k)
    st = kairos.load_state(tmp_path / "k.json")
    assert st["history"][-1]["summary"] == "PR #5 turned red, notified" and st["next"] == clock.t + 60 * 60


def test_run_agent_runs_a_plan_mode_agent_with_the_sleep_tool_and_closes_everything(tmp_path, monkeypatch):
    import pytest

    from alice import agent as agent_mod
    from alice import decider as decider_mod
    from alice import tools as tools_mod
    from alice.providers import router as router_mod
    from alice.tools.base import Tool

    log: list = []

    class Router:
        def __init__(self, c, background=False):
            log.append(("router", background))

        def close(self):
            log.append("router closed")

    class Decider:
        @classmethod
        def from_config(cls, c, router):
            return cls()

        def close(self):
            log.append("decider closed")

    def named(n):
        return type(n, (Tool,), {"name": n, "description": "", "parameters": {}})()

    class Agent:
        fail = False

        def __init__(self, c, router, tools, ctx, perms, ui, decider):
            log.append(("agent", [t.name for t in tools], perms.mode, ui.approve, set(ctx.state["tool_groups"])))
            self.ctx = ctx

        def run_turn(self, prompt):
            if Agent.fail:
                raise RuntimeError("all providers failed")
            self.ctx.state["kairos_sleep"] = (90, "quiet")
            return "sessiz"

    monkeypatch.setattr(router_mod, "Router", Router)
    monkeypatch.setattr(decider_mod, "Decider", Decider)
    monkeypatch.setattr(agent_mod, "Agent", Agent)
    monkeypatch.setattr(tools_mod, "all_tools", lambda c: [named("read_file"), named("enter_plan_mode")])
    monkeypatch.setattr(tools_mod, "cleanup", lambda ctx: log.append("cleanup"))
    k = kairos.Kairos(cfg(), idle=lambda: None, path=tmp_path / "k.json")
    assert k._run_agent("wake") == ("sessiz", (90, "quiet"))
    assert log == [("router", True), ("agent", ["read_file", "kairos_sleep"], "plan", "n", {"notify"}),
                   "cleanup", "decider closed", "router closed"]
    log.clear()
    Agent.fail = True
    with pytest.raises(RuntimeError, match="all providers failed"):
        k._run_agent("wake")
    assert log[-3:] == ["cleanup", "decider closed", "router closed"]
