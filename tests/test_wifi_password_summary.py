"""The wifi tool's summary line (activity row, approval prompt) must not show the Wi-Fi password."""

from __future__ import annotations

import json

from alice.tools.home import Wifi


def test_connect_summary_hides_the_password():
    s = Wifi().summary({"action": "connect", "ssid": "Home", "password": "hunter2-secret"})
    assert "hunter2-secret" not in s
    assert json.loads(s) == {"action": "connect", "ssid": "Home", "password": "***"}


def test_summary_does_not_change_the_arguments_that_run():
    args = {"action": "connect", "ssid": "Home", "password": "hunter2-secret"}
    Wifi().summary(args)
    assert args["password"] == "hunter2-secret"


def test_summary_without_a_password_is_unchanged():
    assert json.loads(Wifi().summary({"action": "connect", "ssid": "Home"})) == {"action": "connect", "ssid": "Home"}
    assert json.loads(Wifi().summary({"action": "status"})) == {"action": "status"}
    assert json.loads(Wifi().summary({"action": "connect", "ssid": "Home", "password": ""})) == \
        {"action": "connect", "ssid": "Home", "password": ""}


def test_a_long_password_is_not_leaked_through_the_cut_either():
    s = Wifi().summary({"action": "connect", "ssid": "N" * 60, "password": "p" * 200})
    assert "pppp" not in s
