"""gmail: an internalDate too large for the platform's clock shows no date instead of breaking the whole listing."""

from __future__ import annotations

from alice.tools import gmail


def msg(date):
    return {"id": "m1", "internalDate": date, "payload": {"headers": [{"name": "Subject", "value": "S"}]}}


def test_out_of_range_date_is_empty():
    assert gmail._when(msg("9" * 30)) == ""


def test_listing_line_with_an_out_of_range_date():
    assert gmail.line("okul", msg("9" * 30)).startswith("[okul] id=m1 |  | ")


def test_normal_date_still_shows():
    assert gmail._when(msg("1761130000000")) != ""
