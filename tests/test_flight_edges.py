"""Edge paths of the flight companion (alice/sims/flight.py): spoken clock suffixes, learned cruise fuel and flight
history files that are broken, alerts after a mission restart, and the report helpers."""

from __future__ import annotations

import json

import pytest

from alice.sims import flight
from alice.sims.flight import (FlightCompanion, FlightState, _bearing_nm, _svg_line, band_name, clock_from, clock_loc,
                               coach, describe_extra, learn_cruise, learned_cruise, load_history, profile_for,
                               save_debrief)


@pytest.fixture(autouse=True)
def english(monkeypatch):
    monkeypatch.setenv("ALICE_SPEECH_LANG", "en")
    flight._learned_cache.clear()


class Rec:
    def __init__(self):
        self.said: list[tuple[str, str, str]] = []
        self.shown: list[tuple[str, dict]] = []
        self.debriefs = []

    def say(self, text, severity, emotion):
        self.said.append((text, severity, emotion))

    def texts(self) -> str:
        return " | ".join(t for t, _, _ in self.said)


def st(t, **kw) -> FlightState:
    base = dict(source="dcs", aircraft="F-16C_50", ias=150.0, tas=160.0, alt=3000.0, agl=2900.0, vv=0.0, aoa=3.0,
                g=1.0, fuel_kg=3000.0, burn_kgs=0.8, chaff=60, flare=30, gear=0.0, x=0.0, z=0.0, wall=1_000_000 + t)
    base.update(kw)
    return FlightState(t=t, **base)


def airborne(aircraft="F-16C_50", t=0.0, **kw):
    """A companion that has just taken off at time t."""
    r = Rec()
    c = FlightCompanion(r.say, on_debrief=r.debriefs.append, show=lambda kind, **f: r.shown.append((kind, f)))
    c.update(st(t, aircraft=aircraft, ias=0, agl=0.5, **kw))
    c.update(st(t + 1, aircraft=aircraft, **kw))
    assert c.phase == "air"
    return c, r


# ---------------------------------------------------------------------------------------- spoken clock directions
def test_clock_words_in_english_are_the_bare_number():
    assert clock_from(3) == "3" and clock_loc(9) == "9"


def test_clock_words_in_turkish(monkeypatch):
    monkeypatch.setenv("ALICE_SPEECH_LANG", "tr")
    assert clock_from(3) == "3'ten" and clock_loc(6) == "6'daki"
    # Not a number (a sector name from a mod): the default suffix instead of a crash
    assert clock_from("on") == "on'den" and clock_loc(None) == "None'deki"
    assert clock_from(13) == "13'den" and clock_loc(0) == "0'deki"


# ------------------------------------------------------------------------------------ learned cruise fuel files
def test_learn_cruise_skips_files_that_are_not_flight_records(tmp_path):
    (tmp_path / "20260101-1000.json").write_text("[1, 2, 3]", encoding="utf-8")
    (tmp_path / "20260101-1100.json").write_text('{"aircraft": "F-16C", "series": [1]}', encoding="utf-8")
    (tmp_path / "20260101-1200.json").write_text("{broken", encoding="utf-8")
    (tmp_path / "cruise.json").write_text('{"F-16C": {"kg_nm": 4.0, "parts": 3}}', encoding="utf-8")  # its own output
    assert learn_cruise(tmp_path) == {}
    assert json.loads((tmp_path / "cruise.json").read_text(encoding="utf-8")) == {}


def test_learn_cruise_still_returns_when_the_folder_cannot_be_written(tmp_path):
    blocker = tmp_path / "flights"
    blocker.write_text("not a folder", encoding="utf-8")
    assert learn_cruise(blocker) == {}


@pytest.mark.parametrize("body", ["{not json", "[1, 2]", '{"F-16C": [4.2]}', '{"F-16C": {"kg_nm": "lots"}}',
                                  '{"F-16C": {"parts": 3}}'])
def test_learned_cruise_ignores_a_broken_cruise_file(tmp_path, body):
    (tmp_path / "cruise.json").write_text(body, encoding="utf-8")
    assert learned_cruise("F-16C", tmp_path) is None


def test_profile_for_survives_a_cruise_file_that_is_a_list():
    path = flight.flights_dir()
    path.mkdir(parents=True, exist_ok=True)
    (path / "cruise.json").write_text("[1]", encoding="utf-8")
    assert profile_for("F-16C_50").cruise_kg_nm == 4.0


def test_learned_cruise_reads_a_good_entry(tmp_path):
    (tmp_path / "cruise.json").write_text('{"F-16C": {"kg_nm": 3.5, "parts": 4}}', encoding="utf-8")
    assert learned_cruise("F-16C", tmp_path) == 3.5 and learned_cruise("A-10C", tmp_path) is None


# ------------------------------------------------------------------------------------------- flight history
def test_load_history_skips_broken_and_non_object_files(tmp_path):
    (tmp_path / "20260101-1000.json").write_text("{broken", encoding="utf-8")
    (tmp_path / "20260101-1100.json").write_text('["a list"]', encoding="utf-8")
    (tmp_path / "20260101-1200.json").write_text('{"start_wall": "soon", "aircraft": "x"}', encoding="utf-8")
    (tmp_path / "20260101-1300.json").write_text('{"start_wall": 100, "aircraft": "F-16C", "series": {}}',
                                                 encoding="utf-8")
    # the unparsable start time only matters when it is compared with `exclude`
    assert [h["aircraft"] for h in load_history(tmp_path)] == ["x", "F-16C"]
    assert [h["aircraft"] for h in load_history(tmp_path, exclude=100.0)] == []
    assert "series" not in load_history(tmp_path)[1]


def _debrief(**kw):
    base = dict(aircraft="F-16C", source="dcs", start_wall=1.0, end_wall=2.0, duration_s=600, max_g=5.0,
                max_ias_kt=400, max_alt_ft=20000, fuel_used_kg=None, min_fuel_kg=None, approach_on_speed_pct=None,
                max_sink_final_ms=None, touchdown_vv_ms=None, chaff_used=None, flare_used=None)
    base.update(kw)
    return flight.Debrief(**base)


def test_coach_softest_landing():
    hist = [{"touchdown_vv_ms": v} for v in (2.0, 2.5, 3.0)]
    assert "softest of your last 3 landings" in coach(_debrief(touchdown_vv_ms=-1.0), hist)


def test_coach_landing_improving():
    hist = [{"touchdown_vv_ms": v} for v in (1.0, 3.0, 3.0)]
    assert "this one 1.5: you're improving" in coach(_debrief(touchdown_vv_ms=-1.5), hist)


def test_coach_approach_above_average():
    hist = [{"approach_on_speed_pct": p} for p in (40, 50, 45)]
    assert "well above your average (45)" in coach(_debrief(approach_on_speed_pct=80), hist)


@pytest.mark.parametrize("used, want", [(600, "clearly less than your average"), (2000, "stayed in afterburner")])
def test_coach_fuel_rate_against_the_same_aircraft(used, want):
    same = [{"aircraft": "F-16C", "duration_s": 1200, "fuel_used_kg": 2000} for _ in range(3)]  # 100 kg a minute
    assert want in coach(_debrief(fuel_used_kg=used), same)


# ------------------------------------------------------------------------------------------- companion paths
def test_mission_restart_resets_the_companion():
    c, r = airborne(t=100)
    c.update(st(20, ias=0, agl=0.5))  # the clock went back: a new mission, back on the ground
    assert c.phase == "ground" and c.takeoff is None


def test_alert_limits_clear_when_the_sim_clock_goes_back():
    c, _ = airborne(t=100)
    assert c._alert_ok(100, "missile") and not c._alert_ok(101, "missile")
    assert c._alert_ok(10, "missile")  # new mission: the old time no longer blocks
    assert c._may_say(100, "six", 45) and not c._may_say(101, "six", 45)
    assert c._may_say(10, "six", 45)


def test_missile_still_shown_on_the_hud_while_it_stays():
    c, r = airborne()
    radar = {"id": "1", "name": "SA-11", "kind": "radar", "clock": 2, "missile": True}
    c.update(st(10, extra={"contacts": [radar]}))
    c.update(st(11, extra={"contacts": [radar]}))
    assert r.texts().count("Missile!") == 1
    arrows = [f for k, f in r.shown if k == "arrow" and f["id"] == "missile"]
    assert len(arrows) == 2 and arrows[-1]["text"] == "MISSILE · SA-11"


def test_combat_log_hits_and_death():
    c, r = airborne()
    c.update(st(10, extra={"hud": [["hit", "Bf 109"], ["killed", "Fw 190"]]}))
    assert "Heavy damage, Bf 109 hit you!" in r.texts() and "Fw 190 shot you down." in r.texts()


def test_no_fuel_reading_skips_the_fuel_checks():
    c, r = airborne()
    c.update(st(10, fuel_kg=None))
    assert len(c.fuel_hist) == 1  # only the takeoff reading


def test_engine_heat_rearms_after_cooling():
    c, r = airborne(aircraft="Bf-109", source="warthunder")
    c.update(st(10, aircraft="Bf-109", source="warthunder", extra={"oil_temp": 110}))
    assert "oil_temp" in c.heat_flags
    c.update(st(20, aircraft="Bf-109", source="warthunder", extra={"oil_temp": 80}))
    assert "oil_temp" not in c.heat_flags


def test_flaps_reminder_reset_when_raised_or_slowing():
    c, r = airborne(aircraft="Yak-52")
    c.update(st(10, aircraft="Yak-52", extra={"flaps": 0.5}))
    assert c.flaps_since == 10
    c.update(st(11, aircraft="Yak-52", ias=50, extra={"flaps": 0.5}))  # slowing down: not cruising any more
    assert c.flaps_since is None
    c.flaps_said = True
    c.update(st(12, aircraft="Yak-52", extra={"flaps": 0.0}))
    assert c.flaps_since is None and c.flaps_said is False


def test_gear_left_down_at_high_speed_is_said_once():
    c, r = airborne()
    c.update(st(10, gear=1.0, ias=160))
    c.update(st(50, gear=1.0, ias=160))
    assert r.texts().count("Gear down at 311 knots") == 1
    c.update(st(51, gear=None))  # gear unknown: nothing to check
    assert r.texts().count("Gear down") == 1


def test_waypoint_without_position_is_skipped():
    c, r = airborne()
    c.update(st(10, x=None, z=None, extra={"wp_x": 100.0, "wp_z": 100.0, "wp_num": 2}))
    assert c.wp_called is None and "waypoint" not in r.texts()


def test_unnumbered_waypoint_is_announced():
    """Bug: an unnumbered waypoint was keyed on None, the same as "nothing announced yet", so it was never called."""
    c, r = airborne()
    c.update(st(10, extra={"wp_x": 1852.0, "wp_z": 0.0}))
    assert "1 miles to the waypoint." in r.texts()
    c.update(st(40, extra={"wp_x": 1852.0, "wp_z": 0.0}))
    assert r.texts().count("to the waypoint") == 1  # the same point is not called again
    c.update(st(70, extra={"wp_x": 0.0, "wp_z": 1852.0}))
    assert r.texts().count("to the waypoint") == 2  # the next one is


def test_last_store_of_a_weapon_gone():
    c, r = airborne()
    c.update(st(10, extra={"weapons": "AIM-120C x2"}))
    c.update(st(30, extra={"weapons": ""}))
    assert "AIM-120C gone." in r.texts()


def test_countermeasures_missing_or_refilled():
    c, r = airborne()
    c.update(st(10, chaff=None, flare=0))
    assert "Flare gone." in r.texts() and "chaff" in c.cm_last
    c.update(st(11, flare=30))
    assert "flare_out" not in c.cm_flags


def test_fast_sink_on_short_final():
    c, r = airborne(t=0)
    c.update(st(100, gear=1.0, ias=70, agl=100, vv=-8, aoa=13))
    assert "You're sinking too fast." in r.texts()


def test_finish_without_takeoff_is_silent():
    c, r = airborne()
    c.takeoff = None
    c._finish(st(10), landed=True)
    assert r.debriefs == []


def test_debrief_spoken_even_if_the_comparison_fails(monkeypatch):
    def boom(**kw):
        raise RuntimeError("history unreadable")

    monkeypatch.setattr(flight, "load_history", boom)
    c, r = airborne(t=0)
    c._finish(st(700), landed=True)
    assert r.debriefs and r.texts().startswith("The flight lasted")


# ------------------------------------------------------------------------------------------- report helpers
def test_bearing_needs_a_position():
    assert _bearing_nm(st(0, x=None), 1.0, 1.0) is None


@pytest.mark.parametrize("mhz, band", [(251.0, "UHF"), (110.3, "NAV (VOR/ILS)"), (124.5, "VHF"), (40.0, "FM"),
                                       (2.0, "frequency")])
def test_band_name(mhz, band):
    assert band_name(mhz) == band


def test_describe_extra_water_ils_and_mode():
    lines = "\n".join(describe_extra(st(0, extra={"water_temp": 90, "ils_glide": -0.2, "ils_side": 0.1,
                                                  "mode": "NAV/ROUTE"})))
    assert "water 90°C" in lines and "glide slope below (-0.20), centre line right (+0.10)" in lines
    assert "system mode: NAV/ROUTE" in lines
    assert "ILS" not in "\n".join(describe_extra(st(0, extra={"ils_glide": 0, "ils_side": 0})))


def test_svg_line_needs_two_points():
    assert _svg_line([0, 1], [None, 5]) == ""


def test_save_debrief_lists_approach_touchdown_and_countermeasures(tmp_path):
    d = _debrief(approach_on_speed_pct=72, touchdown_vv_ms=-1.2, chaff_used=10, flare_used=0,
                 series={"t": [0, 1], "wall": [1, 2], "alt_ft": [0, 100], "g": [1, 1], "ias_kt": [0, 150],
                         "fuel_kg": [3000, 2990]})
    html = save_debrief(d, out=tmp_path).read_text(encoding="utf-8")
    assert "Approach on speed" in html and "72%" in html
    assert "1.2 m/s (236 fpm)" in html and "chaff used" in html and "flare used" not in html
