"""A hand-edited [timeline] section must not stop recording or crash it: a string exclude, a word in a number field,
or a section that is not a table."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from PIL import Image

from alice import timeline
from alice.timeline import Recorder, excluded


@pytest.mark.parametrize(
    "app, title",
    [("chrome.exe", "GitHub - alice-agent"), ("code.exe", "timeline.py"), ("discord.exe", "Discord - #genel")],
)
def test_exclude_written_as_a_string_is_one_word_not_letters(app, title):
    # exclude = "whatsapp" used to be read letter by letter and excluded nearly every window
    assert excluded(app, title, "whatsapp") is False
    assert excluded("whatsapp.exe", "WhatsApp", "whatsapp") is True


def test_exclude_string_matches_title_too():
    assert excluded("chrome.exe", "Banka Hesabım - Ziraat", "ziraat") is True


@pytest.mark.parametrize("extra", [[5, "whatsapp"], [None, "whatsapp"], [True, "whatsapp"]])
def test_exclude_skips_non_strings_instead_of_crashing(extra):
    assert excluded("chrome.exe", "GitHub", extra) is False
    assert excluded("whatsapp.exe", "x", extra) is True


@pytest.mark.parametrize("extra", [[""], ["   "], ["", "  "]])
def test_blank_exclude_words_do_not_exclude_everything(extra):
    assert excluded("chrome.exe", "GitHub", extra) is False


@pytest.mark.parametrize("extra", [5, {"a": 1}, True, None, []])
def test_exclude_of_another_type_is_ignored(extra):
    assert excluded("chrome.exe", "GitHub", extra) is False


def test_exclude_words_are_trimmed_and_case_folded():
    assert excluded("Telegram.exe", "Sohbet", ["  TELEGRAM "]) is True


def test_builtin_exclusions_still_apply_with_bad_extra():
    assert excluded("keepass.exe", "x", 5) is True
    assert excluded("chrome.exe", "InPrivate - Edge", "zzz") is True


@pytest.mark.parametrize(
    "value, out",
    [
        (45, 45.0),
        ("45", 45.0),
        (0.5, 0.5),
        ("30s", 7.0),
        (None, 7.0),
        (-3, 7.0),
        (0, 7.0),
        (float("nan"), 7.0),
        (float("inf"), 7.0),
        (True, 7.0),
        ([], 7.0),
    ],
)
def test_number_falls_back_to_default(value, out):
    assert timeline._number(value, 7) == out


class FakeTimeline:
    def __init__(self):
        self.pruned: list[float] = []
        self.added: list[tuple] = []

    def prune(self, keep_days, now):
        self.pruned.append(keep_days)
        return 0

    def add(self, app, title, text, ts):
        self.added.append((app, title, text))


def rec_with(cfg, **kw):
    kw.setdefault("foreground", lambda: ("chrome.exe", "GitHub - alice-agent", (0, 0, 128, 72)))
    kw.setdefault("grab", lambda box: Image.new("RGB", (128, 72), (0, 0, 0)))
    kw.setdefault("ocr", lambda img: [("pull request", None)])
    return Recorder(FakeTimeline(), cfg, **kw)


@pytest.mark.parametrize("cfg", [True, "on", 1, None, ["x"]])
def test_section_that_is_not_a_table_uses_defaults(cfg):
    rec = rec_with(cfg)
    assert rec.cfg == {}
    assert rec.step(now=1e9) is True
    assert rec.timeline.pruned == [30.0]


@pytest.mark.parametrize("keep_days", ["thirty", None, -1, 0, float("nan"), True])
def test_bad_keep_days_prunes_with_default_and_still_records(keep_days):
    rec = rec_with({"keep_days": keep_days})
    assert rec.step(now=1e9) is True
    assert rec.timeline.pruned == [30.0]


def test_keep_days_as_a_numeric_string_is_honoured():
    rec = rec_with({"keep_days": "7"})
    rec.step(now=1e9)
    assert rec.timeline.pruned == [7.0]


def test_string_exclude_in_the_config_does_not_stop_recording():
    rec = rec_with({"exclude": "whatsapp"})
    assert rec.step(now=1e9) is True and rec.timeline.added


@pytest.mark.parametrize(
    "every, wait", [("30s", 30.0), (None, 30.0), (-10, 30.0), (float("inf"), 30.0), (2, 5.0), ("60", 60.0)]
)
def test_bad_every_does_not_kill_the_recorder_thread(every, wait):
    rec = rec_with({"every": every})
    waits = []
    rec._stop = SimpleNamespace(wait=lambda s: waits.append(s) or True, set=lambda: None)
    rec.run()  # used to raise ValueError and end the thread silently
    assert waits == [wait]


@pytest.mark.parametrize(
    "section, word",
    [(True, "off"), ("yes", "off"), ({"enabled": True}, "on"), ({"enabled": False}, "off"), ({}, "off")],
)
def test_status_with_any_section_shape(monkeypatch, capsys, section, word):
    from alice import config

    monkeypatch.setattr(config, "load_config", lambda: SimpleNamespace(data={"timeline": section}))
    monkeypatch.setattr(timeline, "recording_supported", lambda: True)
    monkeypatch.setattr(timeline, "Timeline", lambda: SimpleNamespace(count=lambda: 0, close=lambda: None))
    assert timeline.timeline_cmd(["status"]) == 0
    assert f"timeline: {word}," in capsys.readouterr().out
