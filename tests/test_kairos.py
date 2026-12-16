"""KAIROS: the background watch. Free checks, sweeps, gates, read-only tools, one notification and cost limits."""

from __future__ import annotations

from datetime import datetime

import pytest

from alice import kairos
from alice.core.modes import Policy
from alice.core.store import Event
from alice.tools.base import NETWORK, READ, SEND, WRITE, Tool, ToolContext, ToolError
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


def at(h, m=0, day=13):
    return datetime(2026, 11, day, h, m).timestamp()


class Runner:
    """A fake sweep: records prompts and what it was given, returns a scripted Outcome."""

    def __init__(self, *outcomes):
        self.outcomes = list(outcomes) or [kairos.Outcome(text="silent")]
        self.calls: list[tuple[str, dict]] = []

    def __call__(self, prompt, extra):
        self.calls.append((prompt, extra))
        out = self.outcomes.pop(0) if len(self.outcomes) > 1 else self.outcomes[0]
        if isinstance(out, Exception):
            raise out
        return out


def make(tmp_path, runner=None, c=None, policy=None, prs=None, **kw):
    clock = Clock(noon())
    k = kairos.Kairos(c or cfg(), runner=runner or Runner(), clock=clock, idle=lambda: 30.0,
                      policy=lambda: policy, path=tmp_path / "k.json", prwatch=prs or (lambda: []), **kw)
    return k, clock


def state(tmp_path):
    return kairos.load_state(tmp_path / "k.json")


def put(tmp_path, **data):
    kairos.save_state(data, tmp_path / "k.json")


def run_sync(k):
    started = k.tick()
    if started:
        k._thread.join(5)
    return started


def ev(i, title, severity="warn", topic="", ts=None, body=""):
    return Event(i, ts or noon() - 60, "info", title, body, severity, topic, True)


class Store:
    def __init__(self, events=()):
        self.rows = list(events)
        self.added = []

    def last_event_id(self):
        return max((e.id for e in self.rows), default=0)

    def events_after(self, after, limit=200):
        return [e for e in self.rows if e.id > after][:limit]

    def events(self, since=None, limit=50):
        return sorted([e for e in self.rows if e.ts >= (since or 0)], key=lambda e: -e.ts)[:limit]

    def add_event(self, *a, **kw):
        self.added.append((a, kw))


# ------------------------------------------------------------------------------------------- schedule
def test_first_tick_schedules_then_sweeps_and_keeps_the_chosen_interval(tmp_path):
    r = Runner(kairos.Outcome(text="silent", sleep=(45, "calm"), tokens=1200))
    k, clock = make(tmp_path, r)
    assert not run_sync(k)  # first start: a little later, not at once
    assert state(tmp_path)["next"] == clock.t + 10 * 60
    clock.t = state(tmp_path)["next"]
    assert run_sync(k)
    st = state(tmp_path)
    assert st["next"] == clock.t + 45 * 60 and st["wakes"] == 1 and st["tokens"] == 1200 and st["last"] == clock.t
    h = st["history"][-1]
    assert h["summary"] == "" and h["reason"] == "scheduled" and h["sleep"] == 45 and h["error"] == ""
    assert "running" not in st
    assert "your scheduled sweep" in r.calls[0][0]
    assert not run_sync(k)  # its time has not come


def test_interval_is_clamped_and_has_a_default(tmp_path):
    k, clock = make(tmp_path, Runner(kairos.Outcome(text="x", sleep=(2, ""))))
    put(tmp_path, next=clock.t)
    run_sync(k)
    assert state(tmp_path)["next"] == clock.t + 20 * 60
    k.runner = Runner(kairos.Outcome(text="silent", sleep=(9999, "")))
    clock.t += 3600
    put(tmp_path, **{**state(tmp_path), "next": clock.t})
    run_sync(k)
    assert state(tmp_path)["next"] == clock.t + 240 * 60
    k.runner = Runner(kairos.Outcome(text="silent"))
    clock.t += 5 * 3600
    put(tmp_path, **{**state(tmp_path), "next": clock.t})
    run_sync(k)
    assert state(tmp_path)["next"] == clock.t + 130 * 60  # (20+240)/2


def test_a_free_check_with_nothing_new_makes_no_model_call(tmp_path):
    r = Runner()
    k, clock = make(tmp_path, r, store=Store())
    put(tmp_path, next=clock.t + 3 * 3600, next_check=clock.t)
    assert not run_sync(k) and not r.calls
    st = state(tmp_path)
    assert st["last_check"] == clock.t and st["next_check"] == clock.t + 15 * 60
    assert not k.tick()  # the next check hasn't come either


def test_a_new_warning_event_starts_a_sweep_once(tmp_path):
    store = Store([ev(1, "old")])
    r = Runner(kairos.Outcome(text="silent", sleep=(120, "")))
    k, clock = make(tmp_path, r, store=store)
    put(tmp_path, next=clock.t + 3 * 3600, next_check=clock.t)
    assert not run_sync(k)  # the first check only sets the cursor: old events are not news
    assert state(tmp_path)["event_id"] == 1
    store.rows += [ev(2, "backup", "info"), ev(3, "KAIROS note", "warn", "kairos"),
                   ev(4, "Disk almost full", "critical", body="C: 98%")]
    clock.t += 16 * 60
    assert run_sync(k)
    prompt = r.calls[0][0]
    assert "something new came in" in prompt and "New since the last look:" in prompt
    assert "[critical] Disk almost full: C: 98%" in prompt.split("Recent events")[0]
    assert "backup" not in prompt.split("Recent events")[0] and "KAIROS note" not in prompt
    st = state(tmp_path)
    assert st["event_id"] == 4 and st["history"][-1]["reason"] == "signal" and st["history"][-1]["signals"] == 1
    assert "event|4" in st["seen"]
    clock.t += 16 * 60
    assert not run_sync(k) and len(r.calls) == 1  # the same event doesn't start a second sweep


def test_a_watched_pr_change_is_a_signal_but_its_first_sight_is_not(tmp_path):
    class W:
        def __init__(self, status, sha="abc", finished=False):
            self.key, self.status, self.sha, self.finished = "o/r#5", status, sha, finished

    watches = [W("watching")]
    r = Runner()
    k, clock = make(tmp_path, r, prs=lambda: watches)
    put(tmp_path, next=clock.t + 3 * 3600, next_check=clock.t)
    assert not run_sync(k) and state(tmp_path)["prs"] == {"o/r#5": "watching|abc"}
    watches[0] = W("ci red", "def")
    clock.t += 16 * 60
    assert run_sync(k) and "Watched PR o/r#5 changed: ci red" in r.calls[0][0]
    watches[0] = W("merged", "def", finished=True)
    clock.t += 16 * 60
    assert not run_sync(k) and state(tmp_path)["prs"] == {}


def test_a_signal_source_that_fails_does_not_stop_the_others(tmp_path):
    class Bad(Store):
        def events_after(self, after, limit=200):
            raise RuntimeError("database is locked")

    def broken_prs():
        raise RuntimeError("prwatch.json unreadable")

    class F:
        text, kind = "Ask how the exam went", "ask"

    class Mem:
        def due_followups(self, now):
            return [F()]

        def followups(self):
            raise RuntimeError("db locked")

    k, clock = make(tmp_path, store=Bad(), prs=broken_prs, memory=lambda: Mem())
    sig = k.signals(clock.t, {"event_id": 3})
    assert [x.text for x in sig] == ["Follow-up due [ask]: Ask how the exam went"]
    assert k.signals(clock.t, {"event_id": 3, "seen": {sig[0].key: clock.t}}) == []


# ------------------------------------------------------------------------------------------- gates
def test_quiet_hours_wait_for_their_end_instead_of_retrying_all_night(tmp_path):
    r = Runner()
    k, clock = make(tmp_path, r, c=cfg(quiet_hours="00:30-07:00"))
    clock.t = at(2)
    put(tmp_path, next=clock.t)
    assert not run_sync(k) and not r.calls
    st = state(tmp_path)
    assert st["next"] == at(7) == st["next_check"] and st["skipped"] == "quiet_hours"
    # A span that wraps midnight: at 23:00 in "22:00-06:30" it ends tomorrow 06:30.
    assert kairos.quiet_end("22:00-06:30", at(23)) == at(6, 30, day=14)
    assert kairos.quiet_end("22:00-06:30", at(12)) is None and kairos.quiet_end("", at(2)) is None


def test_a_muting_mode_postpones_30_minutes(tmp_path):
    k, clock = make(tmp_path, policy=Policy("flight", "warn"))
    put(tmp_path, next=clock.t)
    assert not run_sync(k)
    st = state(tmp_path)
    assert st["next"] == clock.t + 30 * 60 and st["skipped"] == "mode:flight"


def test_daily_sweep_and_token_limits_wait_for_the_next_morning(tmp_path):
    k, clock = make(tmp_path, c=cfg(daily_wakes=2, quiet_hours="00:30-07:15"))
    put(tmp_path, next=clock.t, day="2026-11-13", wakes=2)
    assert not run_sync(k)
    assert state(tmp_path)["next"] == at(7, 15, day=14) and state(tmp_path)["skipped"] == "daily_limit"
    k2, c2 = make(tmp_path / "t", c=cfg(daily_tokens=1000))
    (tmp_path / "t").mkdir()
    kairos.save_state({"next": c2.t, "day": "2026-11-13", "wakes": 1, "tokens": 1000}, tmp_path / "t" / "k.json")
    assert not run_sync(k2)
    st = kairos.load_state(tmp_path / "t" / "k.json")
    assert st["skipped"] == "token_limit" and st["next"] == at(7, 30, day=14)  # no quiet hours: 07:30
    # A new day starts the counts again.
    assert k2._blocked(kairos.settings(k2.cfg), {"day": "2026-11-12", "wakes": 99, "tokens": 10 ** 9}, c2.t) == ""


# ------------------------------------------------------------------------------------------- on/off and wake now
def test_wake_now_only_while_on_and_it_skips_the_gates_once(tmp_path):
    p = tmp_path / "k.json"
    r = Runner()
    k, clock = make(tmp_path, r, c=cfg(enabled=False), policy=Policy("flight", "warn"))
    assert kairos.request_wake(p, cfg=k.cfg) is False and state(tmp_path) == {}  # off: no stale "forced"
    kairos.set_enabled(k.cfg, True, p, now=clock.t)
    put(tmp_path, **{**state(tmp_path), "next": clock.t + 9999})
    assert kairos.request_wake(p, cfg=k.cfg, now=clock.t)
    assert run_sync(k) and "the user asked you to look now" in r.calls[0][0]
    st = state(tmp_path)
    assert st["forced"] is False and st["history"][-1]["reason"] == "forced"
    kairos.set_enabled(k.cfg, False, p)
    assert not k.tick()  # the off switch in the state file overrides the config


def test_turning_off_drops_a_pending_wake_and_turning_on_waits_first_minutes(tmp_path):
    p = tmp_path / "k.json"
    c = cfg()
    kairos.save_state({"enabled": True, "next": 1.0, "forced": True, "skipped": "mode:game"}, p)
    kairos.set_enabled(c, False, p)
    assert "forced" not in kairos.load_state(p)
    kairos.set_enabled(c, True, p, now=noon())
    st = kairos.load_state(p)
    assert st["next"] == noon() + 10 * 60 and "skipped" not in st  # a next from long ago doesn't sweep at once
    kairos.save_state({**st, "next": noon() + 60}, p)
    kairos.set_enabled(c, True, p, now=noon())
    assert kairos.load_state(p)["next"] == noon() + 60  # an earlier pending sweep stays


def test_a_wake_now_pressed_during_a_sweep_runs_right_after_it(tmp_path):
    k, clock = make(tmp_path)

    def runner(prompt, extra):
        kairos.request_wake(tmp_path / "k.json", cfg=k.cfg, now=clock.t)
        return kairos.Outcome(text="silent", sleep=(60, ""))

    k.runner = runner
    put(tmp_path, next=clock.t)
    run_sync(k)
    st = state(tmp_path)
    assert st["forced"] is True and st["next"] == clock.t


# ------------------------------------------------------------------------------------------- outcome
def test_a_failing_sweep_is_recorded_and_the_watch_goes_on(tmp_path):
    store = Store()
    k, clock = make(tmp_path, Runner(RuntimeError("no model")), store=store)
    put(tmp_path, next=clock.t)
    run_sync(k)
    st = state(tmp_path)
    assert st["history"][-1]["error"] == "error: no model" and st["next"] == clock.t + 130 * 60
    assert store.added[-1][0][:3] == ("error", "KAIROS", "error: no model") and store.added[-1][1]["topic"] == "kairos"


def test_a_notification_is_remembered_and_not_sent_again_for_repeat_hours(tmp_path):
    sent = [{"key": "pr:o/r#5:red", "title": "PR #5 is red", "delivered": True}]
    r = Runner(kairos.Outcome(text="Told them PR #5 is red", notified=sent, sleep=(30, "")),
               kairos.Outcome(text="silent"))
    k, clock = make(tmp_path, r, store=Store())
    put(tmp_path, next=clock.t)
    run_sync(k)
    st = state(tmp_path)
    assert st["sent"] == {"pr:o/r#5:red": clock.t}
    assert st["history"][-1]["notified"] == sent and st["history"][-1]["summary"] == "Told them PR #5 is red"
    clock.t += 31 * 60
    run_sync(k)
    prompt, extra = r.calls[1]
    assert extra["sent"] == {"pr:o/r#5:red"} and "Your earlier notifications (key):" in prompt
    assert "Told them PR #5 is red" in prompt.split("Your previous sweeps:")[1]
    clock.t += 25 * 3600
    put(tmp_path, **{**state(tmp_path), "next": clock.t})
    run_sync(k)
    assert r.calls[2][1]["sent"] == set() and state(tmp_path)["sent"] == {}  # older than 24 h: may be sent again


def test_a_stuck_sweep_stops_blocking_after_twice_the_timeout(tmp_path):
    k, clock = make(tmp_path)
    put(tmp_path, next=clock.t)

    class Running:
        @staticmethod
        def is_alive():
            return True

    k._thread, k._started = Running(), clock.t
    clock.t += 9 * 60
    assert k.tick() is False and state(tmp_path) == {"next": noon()}  # nothing moved yet
    clock.t += 2 * 60
    assert run_sync(k)
    assert state(tmp_path)["history"][0]["error"] == "stuck"


# ------------------------------------------------------------------------------------------- context
def test_context_shows_the_newest_events_oldest_first_and_not_its_own(tmp_path):
    rows = [ev(i, f"event {i}", "info", ts=noon() - 3600 + i * 60) for i in range(1, 31)]
    rows.append(ev(99, "KAIROS", "info", "kairos", ts=noon() - 10))
    k, clock = make(tmp_path, store=Store(rows))
    text = k.context(clock.t, {})
    part = text.split("Recent events (the user sees these in the app; last 6 hours):\n")[1].split("\n\n")[0]
    lines = part.splitlines()
    assert len(lines) == 15 and "event 16" in lines[0] and "event 30" in lines[-1]
    assert "KAIROS" not in part and "at the computer" in text


def test_context_without_anything_and_with_failing_parts(tmp_path, monkeypatch):
    from alice import prwatch

    class Bad(Store):
        def events(self, since=None, limit=50):
            raise RuntimeError("database is locked")

    def broken():
        raise RuntimeError("prwatch.json unreadable")

    monkeypatch.setattr(prwatch, "store_path", broken)
    k, clock = make(tmp_path, store=Bad())
    k.idle = broken
    assert k.context(clock.t, {}) == "(nothing worth noting)"
    k2, _ = make(tmp_path, policy=Policy("game", "warn"))
    assert k2.context(clock.t, {}) == "User: at the computer\n\nMode: game"


def test_context_shows_watched_prs_and_coming_follow_ups(tmp_path, monkeypatch):
    from alice import prwatch

    class F:
        def __init__(self, text, due):
            self.text, self.due = text, due

    class Mem:
        def followups(self):
            return [F("Dentist", noon() + 3600), F("Later", noon() + 9 * 86400)]

    monkeypatch.setattr(prwatch, "store_path", lambda: tmp_path)  # exists
    monkeypatch.setattr(prwatch, "load", lambda: ["o/r#5"])
    monkeypatch.setattr(prwatch, "describe", lambda: "o/r#5 [F] CI green")
    k, clock = make(tmp_path, memory=lambda: Mem())
    text = k.context(clock.t, {})
    assert "o/r#5 [F] CI green" in text and "Dentist" in text and "Later" not in text


# ------------------------------------------------------------------------------------------- tools
def test_sleep_tool_records_choice():
    ctx = ToolContext(cwd=".", config=cfg())
    kairos.KairosSleep().run(ctx, minutes=90, reason="calm evening")
    assert ctx.state["kairos_sleep"] == (90, "calm evening")


def test_notify_sends_one_per_sweep_and_refuses_recent_keys():
    got = []
    ctx = ToolContext(cwd=".", config=cfg())
    ctx.state["kairos_send"] = lambda t, b, s: got.append((t, b, s)) or True
    ctx.state["kairos_sent"] = {"pr:o/r#5:red"}
    tool = kairos.KairosNotify()
    with pytest.raises(ToolError, match="already sent to the user"):
        tool.run(ctx, key="pr:o/r#5:red", title="PR #5 is red")
    with pytest.raises(ToolError, match="required"):
        tool.run(ctx, key=" ", title="x")
    assert tool.run(ctx, key="event:dentist", title="Dentist  at 15:00", body="Leave by 14:30.",
                    severity="critical").text == "notification sent"
    assert got == [("Dentist at 15:00", "Leave by 14:30.", "info")]
    assert ctx.state["kairos_notified"] == [{"key": "event:dentist", "title": "Dentist at 15:00", "delivered": True}]
    with pytest.raises(ToolError, match="already sent"):
        tool.run(ctx, key="event:other", title="Other")
    assert len(got) == 1


def test_notify_goes_through_the_core_hub_with_the_kairos_topic(monkeypatch):
    from alice.core import notify as nt

    seen = []

    class Hub:
        def send(self, n):
            seen.append(n)
            return False  # muted by the mode

    monkeypatch.setattr(nt, "ACTIVE", Hub())
    ctx = ToolContext(cwd=".", config=cfg())
    assert "muted" in kairos.KairosNotify().run(ctx, key="k", title="T").text
    assert seen[0].topic == "kairos" and seen[0].kind == "info"
    assert ctx.state["kairos_notified"][0]["delivered"] is False
    monkeypatch.setattr(nt, "ACTIVE", None)
    monkeypatch.setattr(nt, "desktop_notify", lambda n: True)
    assert kairos.deliver("T", "", "info") is True


class Fake(Tool):
    def __init__(self, name, risk=READ, by_action=None):
        self.name, self.risk, self.by_action = name, risk, by_action or {}
        self.description, self.parameters = "", {}

    def risk_for(self, args):
        return self.by_action.get(args.get("action"), self.risk)


def test_permissions_allow_only_reads_of_the_sweeps_own_tools():
    allowed = kairos.allowed_tools(kairos.settings(cfg()))
    perms = kairos.KairosPermissions(allowed)
    ctx = ToolContext(cwd=".", config=cfg())
    gmail = Fake("gmail", READ, {"send": SEND, "archive": WRITE})
    cases = [
        (Fake("phone_call"), {}, "deny"),            # READ, but calls the user: not a sweep tool
        (Fake("subagents"), {}, "deny"),
        (Fake("http_request", NETWORK), {"url": "https://x"}, "deny"),
        (Fake("web_fetch", NETWORK), {"url": "https://example.com"}, "allow"),
        (Fake("weather", NETWORK), {}, "deny"),      # NETWORK only for the plain readers and connectors
        (gmail, {"action": "search"}, "allow"),
        (gmail, {"action": "send"}, "deny"),
        (gmail, {"action": "archive"}, "deny"),
        (Fake("memory"), {"args": ["context", "dentist"]}, "allow"),
        (Fake("memory"), {"args": ["beyin.py", "note-read", "a.md"]}, "allow"),
        (Fake("memory"), {"args": ["note-edit"], "input": "{}"}, "deny"),
        (Fake("memory"), {"args": "task-create x"}, "deny"),
        (Fake("memory"), {"args": []}, "deny"),
        (Fake("now"), {}, "allow"),
        (Fake("kairos_notify"), {"key": "k", "title": "t"}, "allow"),
    ]
    for tool, args, want in cases:
        assert perms.decide(tool, args, ctx) == want, (tool.name, args)
    ConnectTool = type("ConnectTool", (Fake,), {})
    perms_cal = kairos.KairosPermissions({"google_calendar"})
    cal = ConnectTool("google_calendar", NETWORK, {"create": WRITE})
    assert perms_cal.decide(cal, {"action": "list"}, ctx) == "allow"
    assert perms_cal.decide(cal, {"action": "create"}, ctx) == "deny"


def test_the_users_deny_rules_still_apply_and_old_permission_mode_is_ignored():
    c = cfg(permission_mode="yolo")
    c.data["permissions"] = {"deny": ["web_fetch(*secret*)"]}
    assert "permission_mode" not in kairos.settings(c)
    perms = kairos.KairosPermissions(kairos.allowed_tools(kairos.settings(c)))
    ctx = ToolContext(cwd=".", config=c)
    assert perms.mode == "plan"
    assert perms.decide(Fake("web_fetch", NETWORK), {"url": "https://secret.example"}, ctx) == "deny"


def test_mail_is_read_by_default_and_the_core_s_mail_notices_are_not_repeated():
    s = kairos.settings(cfg())
    assert "mail" in s["sources"] and "gmail" in kairos.allowed_tools(s)
    assert "new important e-mails" in kairos.SYSTEM and "isn't in one of those events" in kairos.SYSTEM


def test_sources_choose_the_tools():
    assert kairos.allowed_tools({"sources": []}) == kairos.SOURCE_TOOLS["core"] | kairos.OWN_TOOLS
    with_mail = kairos.allowed_tools({"sources": ["mail", "nonsense"]})
    assert "gmail" in with_mail and "google_calendar" not in with_mail and "web_fetch" not in with_mail


def test_tool_on_off_wake_and_status(tmp_path, monkeypatch):
    from alice.tools.companions import Kairos as KTool

    monkeypatch.setattr(kairos, "_core_running", lambda: False)
    c = cfg(enabled=False)
    ctx = ToolContext(cwd=tmp_path, config=c)
    assert KTool().run(ctx, "status").text.startswith("KAIROS off")
    with pytest.raises(ToolError, match="off"):
        KTool().run(ctx, "wake")
    KTool().run(ctx, "on")
    assert kairos.is_enabled(c)
    text = KTool().run(ctx, "status").text
    assert "KAIROS on" in text and "the core isn't running" in text and "0/16 sweeps" in text
    assert "core isn't running now" in KTool().run(ctx, "wake").text
    monkeypatch.setattr(kairos, "_core_running", lambda: True)
    assert KTool().run(ctx, "wake").text == "KAIROS will sweep on the core's next tick."
    st = kairos.load_state()
    st["history"] = [{"ts": noon(), "summary": "", "notified": [{"key": "k", "title": "PR red"}], "error": ""},
                     {"ts": noon(), "summary": "", "notified": [], "error": ""}]
    kairos.save_state(st)
    text = KTool().run(ctx, "status").text
    assert "silent" in text and text.rstrip().endswith("notified: PR red")  # newest first
    with pytest.raises(ToolError):
        KTool().run(ctx, "explode")


def test_view_reports_schedule_use_and_last_result(tmp_path, monkeypatch):
    import time

    monkeypatch.setattr(kairos, "_core_running", lambda: True)
    now = time.time()
    today = datetime.fromtimestamp(now).strftime("%Y-%m-%d")
    hist = [{"ts": now - 600, "summary": "a"}, {"ts": now - 60, "summary": "b"}]
    kairos.save_state({"next": now + 60, "next_check": now + 30, "last": now - 60, "day": today, "wakes": 2,
                       "tokens": 900, "skipped": "quiet_hours", "running": now - 5, "history": hist},
                      tmp_path / "k.json")
    v = kairos.view(tmp_path / "k.json", cfg())
    assert v["running"] and v["core_running"] and v["wakes"] == 2 and v["tokens"] == 900
    assert v["last_result"]["summary"] == "b" and [h["summary"] for h in v["history"]] == ["b", "a"]
    assert v["daily_wakes"] == 16 and v["daily_tokens"] == 400000 and v["skipped"] == "quiet_hours"
    kairos.save_state({"day": "2001-01-01", "wakes": 9, "tokens": 9, "running": now - 3600}, tmp_path / "k.json")
    v = kairos.view(tmp_path / "k.json", cfg())
    assert v["wakes"] == 0 and v["tokens"] == 0 and not v["running"] and v["last_result"] is None


def test_core_running_reads_the_core_state(monkeypatch):
    from alice.core import service

    monkeypatch.setattr(service, "read_state", lambda: {"running": True})
    assert kairos._core_running() is True

    def broken():
        raise RuntimeError("x")

    monkeypatch.setattr(service, "read_state", broken)
    assert kairos._core_running() is False


# ------------------------------------------------------------------------------------------- the real agent
def _fake_stack(monkeypatch, log):
    from alice import decider as decider_mod

    class Decider:
        @classmethod
        def from_config(cls, c, router):
            return cls()

        def close(self):
            log.append("decider closed")

    monkeypatch.setattr(decider_mod, "Decider", Decider)


def test_run_agent_runs_a_child_agent_with_only_the_sweep_tools(tmp_path, monkeypatch):
    from alice import agent as agent_mod
    from alice import tools as tools_mod
    from alice.providers import router as router_mod

    log: list = []
    _fake_stack(monkeypatch, log)

    class Router:
        def __init__(self, c, background=False):
            log.append(("router", background))

        def close(self):
            log.append("router closed")

    class Agent:
        fail = False

        def __init__(self, c, router, tools, ctx, perms, ui, decider, system_prompt=None, is_child=False):
            log.append(("agent", sorted(t.name for t in tools), type(perms).__name__, ui.approve, is_child))
            self.ctx, self.system, self.cancel, self.on_usage = ctx, system_prompt, __import__("threading").Event(), None
            Agent.last = self

        def run_turn(self, prompt, max_steps=None):
            log.append(("steps", max_steps))
            if Agent.fail:
                raise RuntimeError("all providers failed")
            self.on_usage({"prompt_tokens": 1000, "completion_tokens": 50})
            self.ctx.state["kairos_sleep"] = (90, "quiet")
            self.ctx.state["kairos_notified"] = [{"key": "k", "title": "t", "delivered": True}]
            return "Sent one note"

    def named(n):
        return type(n, (Tool,), {"name": n, "description": "", "parameters": {}})()

    monkeypatch.setattr(router_mod, "Router", Router)
    monkeypatch.setattr(agent_mod, "Agent", Agent)
    monkeypatch.setattr(tools_mod, "all_tools", lambda c: [named(n) for n in ("read_file", "phone_call", "now",
                                                                              "gmail", "web_fetch")])
    monkeypatch.setattr(tools_mod, "cleanup", lambda ctx: log.append("cleanup"))
    k = kairos.Kairos(cfg(sources=["mail"]), idle=lambda: None, path=tmp_path / "k.json")
    out = k._run_agent("wake", {"sent": {"old"}, "settings": kairos.settings(k.cfg)})
    assert (out.text, out.sleep, out.tokens, out.error) == ("Sent one note", (90, "quiet"), 1050, "")
    assert out.notified[0]["key"] == "k" and Agent.last.ctx.state["kairos_sent"] == {"old"}
    assert log == [("router", True),
                   ("agent", ["gmail", "kairos_notify", "kairos_sleep", "now"], "KairosPermissions", "n", True),
                   ("steps", 8), "cleanup", "decider closed", "router closed"]
    assert "You are KAIROS" in Agent.last.system and "in English" in Agent.last.system
    log.clear()
    Agent.fail = True
    with pytest.raises(RuntimeError, match="all providers failed"):
        k._run_agent("wake", {})
    assert log[-3:] == ["cleanup", "decider closed", "router closed"]


def test_run_agent_stops_at_the_token_cap_and_at_the_timeout(tmp_path, monkeypatch):
    from alice import agent as agent_mod
    from alice import tools as tools_mod
    from alice.providers import router as router_mod

    _fake_stack(monkeypatch, [])
    timers = []

    class Timer:
        def __init__(self, secs, fn):
            self.secs, self.fn, self.daemon = secs, fn, False
            timers.append(self)

        def start(self):
            pass

        def cancel(self):
            pass

    class Agent:
        mode = "tokens"

        def __init__(self, *a, **k):
            import threading

            self.ctx, self.cancel, self.on_usage = a[3], threading.Event(), None

        def run_turn(self, prompt, max_steps=None):
            if Agent.mode == "tokens":
                self.on_usage({"input_tokens": 40000, "output_tokens": 10, "cached_tokens": 0})
                self.on_usage({"input_tokens": 40000, "output_tokens": 10})
            else:
                timers[-1].fn()
            assert self.cancel.is_set()
            return "[stopped]"

    monkeypatch.setattr(router_mod, "Router", lambda c, background=False: type("R", (), {"close": lambda s: None})())
    monkeypatch.setattr(agent_mod, "Agent", Agent)
    monkeypatch.setattr(tools_mod, "all_tools", lambda c: [])
    monkeypatch.setattr(tools_mod, "cleanup", lambda ctx: None)
    monkeypatch.setattr(kairos.threading, "Timer", Timer)
    k = kairos.Kairos(cfg(timeout_minutes=2), idle=lambda: None, path=tmp_path / "k.json")
    out = k._run_agent("wake", {})
    assert out.error == "token_limit" and out.text == "" and out.tokens == 80020 and timers[-1].secs == 120
    Agent.mode = "time"
    assert k._run_agent("wake", {}).error == "timeout"


def test_a_real_sweep_cannot_act_and_sends_only_one_notification(tmp_path, monkeypatch):
    """The real Agent and permission layer with a scripted model: the model tries to write and to notify twice."""
    import json as _json

    from alice import decider as decider_mod
    from alice.providers import router as router_mod
    from tests.conftest import FakeProvider

    c = cfg(sources=["memory"])
    script = [
        {"content": "", "tool_calls": [
            {"id": "a", "type": "function", "function": {"name": "memory", "arguments": _json.dumps(
                {"args": ["note-create"], "input": "{\"path\": \"x.md\"}"})}},
            {"id": "b", "type": "function", "function": {"name": "kairos_notify", "arguments": _json.dumps(
                {"key": "event:dentist", "title": "Dentist at 15:00"})}},
            {"id": "c", "type": "function", "function": {"name": "kairos_notify", "arguments": _json.dumps(
                {"key": "event:other", "title": "Second"})}},
            {"id": "d", "type": "function", "function": {"name": "kairos_sleep", "arguments": _json.dumps(
                {"minutes": 30})}}]},
        "Reminded about the dentist",
    ]
    prov = FakeProvider("a", script)
    real_router = router_mod.Router
    monkeypatch.setattr(router_mod, "Router", lambda cfg_, background=False: real_router(
        cfg_, provider_factory=lambda pc: prov, sleep=lambda s: None))
    monkeypatch.setattr(decider_mod.Decider, "from_config", classmethod(lambda cls, c_, r: None))
    sent = []
    monkeypatch.setattr(kairos, "deliver", lambda t, b, s: sent.append(t) or True)
    from alice.tools import meta

    monkeypatch.setattr(meta.Memory, "run", lambda self, ctx, **kw: pytest.fail("memory write ran"))
    k = kairos.Kairos(c, idle=lambda: None, path=tmp_path / "k.json")
    out = k._run_agent("Time: now. Why you woke up: test.", {"settings": kairos.settings(c)})
    assert sent == ["Dentist at 15:00"]
    assert out.notified == [{"key": "event:dentist", "title": "Dentist at 15:00", "delivered": True}]
    assert out.sleep == (30, "") and out.text == "Reminded about the dentist" and out.tokens == 30
    names = {t["function"]["name"] for t in prov.calls[0]["tools"]}
    assert names <= kairos.allowed_tools(kairos.settings(c)) and "phone_call" not in names
    assert prov.calls[0]["messages"][0]["content"].startswith("You are KAIROS")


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


