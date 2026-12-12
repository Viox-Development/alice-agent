"""Samsung TV: a blank app name must not open whichever app happens to be first on the TV."""

from __future__ import annotations

import pytest

from alice.home import samsung

INSTALLED = [{"name": "Exxen", "appId": "3202001019999"}, {"name": "Netflix", "appId": "3201907018807"}]


@pytest.mark.parametrize("name", ["", "   ", "\t\n"])
def test_blank_name_finds_nothing(name):
    assert samsung.find_app(name, INSTALLED) is None


def test_app_without_a_name_is_not_matched_by_a_blank_name():
    assert samsung.find_app(" ", [{"appId": "nameless"}]) is None


def test_real_names_still_work():
    assert samsung.find_app("netflix", INSTALLED) == "3201907018807"
