"""SimHub.status, the War Thunder feed wired by start(), and brief_mission (no game, no screen, no real ~/.alice)."""

from __future__ import annotations

import os
import sys
import threading
from types import SimpleNamespace

import pytest

from alice.hud import screen
from alice.sims import dcs, hub, kneeboard, vision, warthunder
from alice.sims.dcs import MissionInfo, Waypoint
from alice.sims.flight import KT, FlightState
from alice.sims.hub import SimHub

REAL_EXCLUSIVE_FULLSCREEN = screen.exclusive_fullscreen


class FakeStore:
    def __init__(self):
        self.events: list[tuple] = []
        self.rows: list = []

    def add_event(self, kind, title, body="", severity="info", topic=""):
        self.events.append((kind, title, body, severity, topic))

    def add_many(self, rows):
        self.rows.extend(rows)


class FakeNotifier:
    def __init__(self):
        self.sent = []

    def send(self, n):
        self.sent.append(n)


@pytest.fixture(autouse=True)
def reset_active(monkeypatch):
    monkeypatch.setattr(hub, "ACTIVE", None)


def make_hub(cfg=None, show=None) -> SimHub:
    return SimHub(cfg or {}, FakeStore(), FakeNotifier(), show=show)


def state(**kw) -> FlightState:
    base = dict(t=10.0, source="warthunder", aircraft="f_16a", ias=150.0, tas=160.0, alt=3048.0, agl=3000.0,
                vv=0.0, g=1.5, fuel_kg=None, heading=0.0)
    base.update(kw)
    return FlightState(**base)


def airborne(h, src="warthunder", **kw):
    c = h.companion(src)
    c.phase = "air"
    c.profile = SimpleNamespace(name="F-16A", reserve_kg=450, cruise_kg_nm=4.0)
    c.last_state = state(source=src, **kw)
    return c


# -------------------------------------------------------------------- status


def test_status_with_no_sim():
    assert make_hub().status() == "you are not flying right now"


def test_status_dcs_session_without_data_gives_the_restart_hint():
    h = make_hub()
    h.companion("dcs")
    assert h.status().startswith("No data came from DCS in this session.")
    h.cfg["dcs"] = False
    assert h.status() == "you are not flying right now"


def test_status_with_war_thunder_data_lists_map_enemies_nearest_four():
    h = make_hub()
    planes = [{"kind": "aircraft", "clock": i, "dist_m": 1000.0 * i, "name": "Fighter"} for i in range(1, 6)]
    sam = {"kind": "sam", "clock": 3, "dist_m": 9000.0, "name": "SAM", "range_m": 18000.0}
    airborne(h, alt=3048.0, ias=300 * KT, g=2.0, extra={"contacts": planes + [sam]})
    lines = h.status().splitlines()
    assert lines[0] == "warthunder: F-16A, 10,000 ft, 300 kt, 2.0 G"
    assert ("  nearest enemies (on the mini-map, altitude unknown): 1 o'clock 1.0 km, 2 o'clock 2.0 km, "
            "3 o'clock 3.0 km, 4 o'clock 4.0 km") in lines
    assert "  weapons/ammunition: War Thunder doesn't publish this, UNKNOWN" in lines
    assert not any("RWR" in ln or "no enemy" in ln for ln in lines)


def test_status_with_war_thunder_data_and_an_empty_map():
    h = make_hub()
    airborne(h, extra={"contacts": []})
    assert h.status().splitlines()[-1] == "  no enemy/radar in sight"


def test_status_without_contact_data_says_nothing_about_enemies():
    h = make_hub()
    airborne(h)
    assert "enem" not in h.status()


def test_status_with_dcs_data_shows_rwr_locks_missiles_and_alerts():
    h = make_hub()
    radars = [{"kind": "radar", "name": "SA-6", "clock": 2, "lock": True, "missile": False},
              {"kind": "radar", "name": "MiG-29", "clock": 10, "lock": True, "missile": True},
              {"kind": "radar", "name": "EWR", "clock": 6, "lock": False, "missile": False}]
    c = airborne(h, src="dcs", x=None, z=None, fuel_kg=1500.0, extra={"contacts": radars, "weapons": "AIM-9 x2"})
    c.alt_alert_ft, c.fuel_alert_kg = 15000.0, 800.0
    lines = h.status().splitlines()
    assert lines[0].startswith("dcs: F-16A, ")
    assert "  RWR: SA-6 2 o'clock (lock), MiG-29 10 o'clock (MISSILE), EWR 6 o'clock" in lines
    assert "  alert set: will be said at 15000 ft" in lines
    assert "  alert set: will be said when fuel drops to 800 kg" in lines
    assert not any("nearest enemies" in ln or "UNKNOWN" in ln for ln in lines)


def test_status_with_both_sims_flying_lists_both():
    h = make_hub()
    airborne(h, src="dcs", extra={"weapons": "gun"})
    airborne(h, src="warthunder")
    out = h.status()
    assert "dcs: F-16A" in out and "warthunder: F-16A" in out


# ------------------------------------------------------------ War Thunder feed


class FakePoller:
    instances: list = []

    def __init__(self, on_state, on_end=lambda: None, on_metrics=lambda rows: None, **kw):
        self.on_state, self.on_end, self.on_metrics, self.kw = on_state, on_end, on_metrics, kw
        self.started = self.stopped = False
        FakePoller.instances.append(self)

    def start(self):
        self.started = True
        return self

    def stop(self):
        self.stopped = True


class FakeTracker:
    """Stands in for the touchdown tracker in front of the callout logic: records what it is fed."""

    fed: list = []

    def __init__(self, companion):
        self.c = companion

    def feed(self, s):
        FakeTracker.fed.append((self.c, s))
        self.c.last_state = s


class FakeWatcher:
    def __init__(self, region, cfg):
        self.region, self.cfg = region, cfg
        self.pokes = 0
        self.seen: list = []
        self.stopped = False

    def poke(self):
        self.pokes += 1

    def contacts(self):
        return self.seen

    def stop(self):
        self.stopped = True


@pytest.fixture
def wt(monkeypatch):
    FakePoller.instances, FakeTracker.fed = [], []
    monkeypatch.setattr(warthunder, "WarThunderPoller", FakePoller)
    monkeypatch.setattr(hub, "TouchdownTracker", FakeTracker)
    monkeypatch.setattr(vision, "MissileWatcher", FakeWatcher)
    monkeypatch.setattr(screen, "exclusive_fullscreen", lambda: False)

    def start(cfg=None, show=None):
        h = make_hub({"dcs": False, **(cfg or {})}, show=show)
        h.start()
        [p] = FakePoller.instances
        return h, p

    yield start
    if hub.ACTIVE is not None:
        hub.ACTIVE.stop()


def test_war_thunder_update_reaches_the_callout_logic(wt):
    h, p = wt({"warthunder_nick": "Ace1"})
    assert p.started and p.kw["nick"] == "Ace1"
    comp = h.companions["warthunder"]
    s = state(extra={"contacts": [{"kind": "aircraft", "clock": 12, "dist_m": 900.0}]})
    p.on_state(s)
    assert FakeTracker.fed == [(comp, s)] and comp.last_state is s
    assert s.extra["contacts"] == [{"kind": "aircraft", "clock": 12, "dist_m": 900.0}]  # untouched without vision


def test_war_thunder_metrics_reach_the_store(wt):
    h, p = wt()
    p.on_metrics([("wt.alt_m", 3000.0, None), ("wt.g", 2.0, None)])
    assert h.store.rows == [("wt.alt_m", 3000.0, None), ("wt.g", 2.0, None)]


def test_war_thunder_nick_left_empty_is_none(wt):
    _, p = wt({"warthunder_nick": ""})
    assert p.kw["nick"] is None


def test_war_thunder_match_end_closes_the_flight(wt, monkeypatch):
    after = threading.Event()
    monkeypatch.setattr(SimHub, "_after_death", lambda self, comp: after.set())
    h, p = wt()
    comp = h.companions["warthunder"]
    ended = []
    monkeypatch.setattr(comp, "session_end", lambda: ended.append(1))
    p.on_end()
    assert ended == [1] and after.wait(5)


def test_missile_seen_on_screen_joins_the_map_contacts(wt):
    h, p = wt({"missile_vision": True, "vision_region": [10, 20, 300, 200], "vision": {"confirm": 2}})
    watcher = h._parts[0]
    assert isinstance(watcher, FakeWatcher) and watcher.region == (10, 20, 300, 200) and watcher.cfg == {"confirm": 2}

    s = state(extra={"contacts": [{"kind": "aircraft", "clock": 12}]})
    p.on_state(s)
    assert watcher.pokes == 1 and len(s.extra["contacts"]) == 1  # nothing seen yet

    watcher.seen = [{"kind": "radar", "missile": True, "clock": 6}]
    s2 = state()
    p.on_state(s2)
    assert watcher.pokes == 2 and s2.extra["contacts"] == watcher.seen
    h.stop()
    assert watcher.stopped and p.stopped


def test_missile_vision_without_a_region_uses_the_default_for_1080p_if_the_screen_cant_be_read(wt, monkeypatch):
    from alice.tools import imaging

    def no_screen():
        raise OSError("no display")

    monkeypatch.setattr(imaging, "screen_capture", no_screen)
    h, _ = wt({"missile_vision": True})
    assert h._parts[0].region == vision.default_region(1080)


def test_fullscreen_warning_is_said_once_per_core_run(wt, monkeypatch):
    monkeypatch.setattr(screen, "exclusive_fullscreen", lambda: True)
    h, p = wt(show=lambda *a, **k: None)
    p.on_state(state())
    [n] = h.notifier.sent
    assert n.body.startswith("War Thunder ") and "HUD" in n.body and n.severity == "info"  # spoken in Turkish in tests
    h.companions["warthunder"].last_state = None  # a new match
    p.on_state(state())
    assert len(h.notifier.sent) == 1


def test_no_fullscreen_check_without_the_hud(wt, monkeypatch):
    checked = []
    monkeypatch.setattr(screen, "exclusive_fullscreen", lambda: checked.append(1) or True)
    h, p = wt()
    p.on_state(state())
    assert checked == [] and h.notifier.sent == []


def test_fullscreen_is_never_reported_off_windows(wt, monkeypatch):
    monkeypatch.setattr(screen, "exclusive_fullscreen", REAL_EXCLUSIVE_FULLSCREEN)
    monkeypatch.setattr(sys, "platform", "linux")
    h, p = wt(show=lambda *a, **k: None)
    p.on_state(state())
    assert h.notifier.sent == []


# ------------------------------------------------------------- brief_mission

MISSION = MissionInfo("Red Flag", "F-16C_50", "Viper 1", 251.0,
                      [Waypoint("Takeoff", 0, 0, 0), Waypoint("WP1", 18520, 0, 15000)], "Hit the SA-6 site.")


@pytest.fixture
def mission(tmp_path, monkeypatch):
    miz = tmp_path / "tempMission.miz"
    miz.write_bytes(b"not read: read_mission is faked")
    saved = tmp_path / "Saved Games" / "DCS"
    saved.mkdir(parents=True)
    calls = SimpleNamespace(read=[], written=[], current=miz, dirs=[saved])
    monkeypatch.setattr(dcs, "current_mission", lambda: calls.current)
    monkeypatch.setattr(dcs, "saved_games_dirs", lambda: calls.dirs)

    def read(path):
        calls.read.append(path)
        return MISSION

    monkeypatch.setattr(dcs, "read_mission", read)
    monkeypatch.setattr(kneeboard, "load_notes", lambda: [{"text": "bingo 1500"}])
    monkeypatch.setattr(kneeboard, "render", lambda info, notes: [("page", info.name, len(notes))])
    monkeypatch.setattr(kneeboard, "write", lambda pages, dirs: calls.written.append((pages, dirs)))
    calls.miz = miz
    return calls


def test_brief_mission_speaks_and_updates_the_kneeboard_once_per_mission(mission):
    h = make_hub()
    text = h.brief_mission()
    assert text == dcs.briefing_text(MISSION) and "Red Flag" in text
    [n] = h.notifier.sent
    assert n.body == text and n.kind == "flight"
    assert mission.read == [mission.miz]
    assert mission.written == [([("page", "Red Flag", 1)], kneeboard.kneeboard_dirs(mission.dirs))]

    assert h.brief_mission() == ""  # same mission: not again
    assert len(h.notifier.sent) == 1 and len(mission.read) == 1 and len(mission.written) == 1


def test_brief_mission_again_when_the_mission_file_changes(mission):
    h = make_hub()
    h.brief_mission()
    st = mission.miz.stat()
    os.utime(mission.miz, (st.st_atime, st.st_mtime + 60))  # the mission was reloaded or edited
    assert h.brief_mission() != "" and len(h.notifier.sent) == 2


def test_brief_mission_with_an_explicit_path(mission, tmp_path):
    other = tmp_path / "other.miz"
    other.write_bytes(b"x")
    h = make_hub()
    assert h.brief_mission(other) != ""
    assert mission.read == [other]


def test_no_loaded_mission_does_nothing(mission):
    mission.current = None
    h = make_hub()
    assert h.brief_mission() == ""
    assert h.notifier.sent == [] and h.store.events == [] and mission.read == []


def test_missing_mission_file_does_nothing_but_log(mission, tmp_path):
    h = make_hub()
    assert h.brief_mission(tmp_path / "gone.miz") == ""
    assert h.notifier.sent == [] and mission.read == [] and mission.written == []
    [(kind, title, _body, severity, topic)] = h.store.events
    assert (kind, title, severity, topic) == ("info", "Could not read the DCS mission", "info", "flight")


def test_unreadable_mission_is_logged_and_not_spoken(mission, monkeypatch):
    def broken(path):
        raise ValueError("x" * 500)

    monkeypatch.setattr(dcs, "read_mission", broken)
    h = make_hub()
    assert h.brief_mission() == ""
    assert h.notifier.sent == [] and h.store.events[0][2] == "x" * 200  # the error is cut to 200 characters


def test_no_saved_games_folder_skips_the_kneeboard(mission):
    mission.dirs = []
    h = make_hub()
    assert h.brief_mission() != "" and mission.written == []


def test_kneeboard_failure_does_not_stop_the_briefing(mission, monkeypatch):
    def fail(pages, dirs):
        raise PermissionError("kneeboard folder is read-only")

    monkeypatch.setattr(kneeboard, "write", fail)
    h = make_hub()
    assert h.brief_mission() == dcs.briefing_text(MISSION) and len(h.notifier.sent) == 1


def test_new_dcs_session_on_the_ground_starts_a_briefing_in_the_background(monkeypatch):
    """The DCS feed hands a new ground session to brief_mission on its own thread."""
    briefed = threading.Event()
    parts = []

    class FakeListener:
        def __init__(self, feed, *a, **kw):
            self.feed = feed
            parts.append(self)

        def start(self):
            return self

        def stop(self):
            pass

    monkeypatch.setattr(dcs, "DCSListener", FakeListener)
    monkeypatch.setattr(dcs, "ensure_installed", lambda **kw: [])
    monkeypatch.setattr(hub, "TouchdownTracker", FakeTracker)
    monkeypatch.setattr(SimHub, "brief_mission", lambda self, path=None: briefed.set() or "")
    h = make_hub({"warthunder": False})
    h.start()
    try:
        parts[0].feed(state(source="dcs", ias=0.0))
        assert briefed.wait(5)
    finally:
        h.stop()
