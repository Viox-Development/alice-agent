"""The weekly summary says nothing for a week of short program use, and a strange state file does not stop it."""

from __future__ import annotations

import json
from datetime import datetime
from types import SimpleNamespace

import pytest

from alice.extras import weekly

SUNDAY_EVENING = datetime(2026, 11, 1, 20).timestamp()


class ShortUseStore:
    """Ten minutes of Notepad all week: below the 20 minute floor for "most used programs"."""

    def texts(self, key, since, until):
        return [(SUNDAY_EVENING - 3600, "notepad.exe"), (SUNDAY_EVENING - 3000, "notepad.exe")]

    def mode_spans(self, mode, since, until):
        return []

    def events(self, since, kind, limit):
        return []


class Router:
    def __init__(self):
        self.calls = 0

    def chat(self, *a, **k):
        self.calls += 1
        return SimpleNamespace(message={"content": "Made-up week."})


def test_short_program_use_adds_no_empty_line():
    assert weekly.gather(ShortUseStore(), now=SUNDAY_EVENING, flights=[]) == {}


def test_short_program_use_sends_no_summary_and_asks_no_model(tmp_path):
    sent, router = [], Router()
    text = weekly.maybe_send(
        ShortUseStore(), None, router, lambda t, b: sent.append(b) or True, now=SUNDAY_EVENING, path=tmp_path / "w.json"
    )
    assert text is None and sent == [] and router.calls == 0


def test_programs_below_the_floor_are_left_out_of_a_real_line():
    class Store(ShortUseStore):
        def texts(self, key, since, until):
            return [(i * 60.0, "dcs.exe") for i in range(31)] + [(31 * 60.0 + i * 60, "notepad.exe") for i in range(6)]

    assert weekly.gather(Store(), now=SUNDAY_EVENING, flights=[]) == {"most used programs": "DCS 0.5 h"}


@pytest.mark.parametrize("content", ["[]", "null", '"2026-10-26"', "3"])
def test_a_state_file_with_other_json_is_read_as_empty(content, tmp_path):
    path = tmp_path / "w.json"
    path.write_text(content, encoding="utf-8")
    flights = [{"aircraft": "F-16C", "start_wall": SUNDAY_EVENING - 60, "duration_s": 600}]
    sent = []
    text = weekly.maybe_send(
        None, None, None, lambda t, b: sent.append(b) or True, now=SUNDAY_EVENING, path=path, flights=flights
    )
    assert text and "F-16C 1" in text and sent == [text]
    assert json.loads(path.read_text(encoding="utf-8")) == {"week": "2026-10-26"}
