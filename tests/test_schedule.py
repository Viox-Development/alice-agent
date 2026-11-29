"""Regression tests for cron rule matching (alice/core/schedule.py) (#521).

Fixed datetimes only: no clock, network, device or program access. 2026-11-29 is a Sunday.
"""

from datetime import datetime

import pytest

from alice.core.schedule import Cron

SUNDAY = datetime(2026, 11, 29, 13, 5)  # minute 5, hour 13, day 29, month 11, Sunday
MONDAY = datetime(2026, 11, 30, 13, 5)


def test_star_matches_any_fixed_time():
    assert Cron("* * * * *").matches(SUNDAY)
    assert Cron("* * * * *").matches(MONDAY)
    assert Cron("* * * * *").matches(datetime(2026, 12, 1, 0, 0))


def test_range_matches_only_values_inside_it():
    rule = Cron("5-7 13 29 11 0")
    assert rule.matches(datetime(2026, 11, 29, 13, 5))
    assert rule.matches(datetime(2026, 11, 29, 13, 7))
    assert not rule.matches(datetime(2026, 11, 29, 13, 8))
    assert not rule.matches(datetime(2026, 11, 29, 14, 5))


def test_list_matches_only_listed_values():
    rule = Cron("5 13,14 29 11 0")
    assert rule.matches(datetime(2026, 11, 29, 13, 5))
    assert rule.matches(datetime(2026, 11, 29, 14, 5))
    assert not rule.matches(datetime(2026, 11, 29, 15, 5))


def test_step_matches_multiples_from_the_range_start():
    rule = Cron("*/15 13 29 11 0")
    assert rule.matches(datetime(2026, 11, 29, 13, 0))
    assert rule.matches(datetime(2026, 11, 29, 13, 45))
    assert not rule.matches(datetime(2026, 11, 29, 13, 7))


def test_weekday_zero_and_seven_both_mean_sunday():
    assert Cron("5 13 * * 0").matches(SUNDAY)
    assert Cron("5 13 * * 7").matches(SUNDAY)
    assert not Cron("5 13 * * 0").matches(MONDAY)
    assert Cron("5 13 * * 1").matches(MONDAY)


def test_invalid_field_is_rejected():
    with pytest.raises(ValueError):
        Cron("60 * * * *")  # minute out of range
    with pytest.raises(ValueError):
        Cron("* * * * 8")  # weekday out of range
    with pytest.raises(ValueError):
        Cron("*/0 * * * *")  # step must be positive
