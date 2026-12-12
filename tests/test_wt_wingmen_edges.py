"""War Thunder telemetry and DCS wingman settings: the less common inputs."""

from __future__ import annotations

import pytest

from alice.sims import warthunder as wt
from alice.sims import wingmen


def test_absolute_rpm_when_the_percentage_is_missing():
    s = wt.to_state({"valid": True, "RPM 1": 2400}, {"type": "p-51d"}, 1.0)
    assert s.extra["rpm_abs"] == 2400.0 and "rpm" not in s.extra
    s = wt.to_state({"valid": True, "RPM throttle 1, %": 90, "RPM 1": 2400}, {}, 1.0)
    assert s.extra["rpm"] == 90.0 and "rpm_abs" not in s.extra
    assert wt.to_state({"valid": False}, {}, 1.0) is None


@pytest.mark.parametrize("color, enemy", [
    ("#f40C00", True), ("#ff6464", True), ("#0f0", False), ("", False), ("#zzzzzz", False), ("#174DFF", False),
])
def test_enemy_colors(color, enemy):
    assert wt._enemy(color) is enemy


@pytest.mark.parametrize("objs, info", [
    ([{"icon": "Fighter", "type": "aircraft", "color": "#f40C00"}], {"map_min": [0, 0], "map_max": [1000, 1000]}),
    ([{"icon": "Player", "x": 0.5, "y": 0.5}], {}),
    ([{"icon": "Player", "x": 0.5, "y": 0.5}], {"map_min": [0, 0], "map_max": [1000, 0]}),
])
def test_contacts_need_a_player_and_a_map(objs, info):
    assert wt.contacts(objs, info) == []


def test_damage_to_the_player_is_a_hit():
    msgs = [{"msg": "=ENM= Enemy_One (▄Su-30MK) critically damaged =TAG= Pilot_One (␗Su-30MKK)"},
            {"msg": "=ENM= Enemy_One (▄Su-30MK) severely damaged =TAG= Pilot_One (␗Su-30MKK)"},
            {"msg": "=TAG= Pilot_One (␗Su-30MKK) critically damaged =ENM= Enemy_One (▄Su-30MK)"},
            {"msg": "not a combat line"}, {}]
    assert wt.hud_events(msgs, "=TAG= Pilot_One") == [("hit", "Su-30MK"), ("hit", "Su-30MK")]


@pytest.mark.parametrize("cfg, expected", [
    (None, (wingmen.PORT, [])),
    ({"dcs_wingmen_port": "yok", "dcs_wingmen": "Uzi"}, (wingmen.PORT, ["Uzi"])),
    ({"dcs_wingmen_port": None}, (wingmen.PORT, [])),
    ({"dcs_wingmen_port": "41300", "dcs_wingmen": ["a", " ", *map(str, range(12))]},
     (41300, ["a", "0", "1", "2", "3", "4", "5", "6", "7"])),
])
def test_wingman_settings(cfg, expected):
    assert wingmen.settings(cfg) == expected
