"""The small text helpers that outlived the old memory engine (alice/textkit.py)."""

from __future__ import annotations

from alice.textkit import ago, fold, parse_json, terms


def test_fold_and_terms_are_turkish_aware():
    assert fold("IŞIK İzmir") == "isik izmir"
    # stop words and short words drop out; Turkish suffixes are cut to a 4-letter stem
    assert terms("Kahveyi ve filmini seviyorum, bu 3 GB") == ["kahv", "film", "sevi", "3"]


def test_parse_json_takes_the_object_out_of_a_reply():
    assert parse_json('Here: {"a": 1} done') == {"a": 1}
    assert parse_json("no json") == {} and parse_json("[1, 2]") == {} and parse_json("{bad}") == {}


def test_ago():
    now = 1_000_000_000.0
    day = 86400
    assert [ago(now - d * day, now) for d in (0.5, 1.5, 5, 60, 800)] == [
        "today", "yesterday", "5 days ago", "2 months ago", "2 years ago"]
