"""Tests for the wingman coach's remaining paths (loading flights, the six, SAM and killer patterns) and for the DCS
kneeboard pages: notes on disk, page breaks, the waypoint table, the briefing page and writing the PNG files."""

from __future__ import annotations

import json

import pytest

from alice.sims import coach, kneeboard as kb
from alice.sims.dcs import MissionInfo, Waypoint

PIL = pytest.importorskip("PIL")


def ctx(low=False, turning=False, six=False, sam=False, killer=""):
    return {"end": 0.0, "aircraft": "f16", "low": low, "turning": turning, "six": six, "sam": sam, "killer": killer}


@pytest.fixture
def english(monkeypatch):
    """Plain English sentences: the patterns' wording without the Turkish catalog."""
    monkeypatch.setattr(coach, "speech_language", lambda: "en")
    monkeypatch.setattr(coach, "spoken", lambda text, /, **v: text.format(**v))


# ------------------------------------------------------------------------------------------------------- coach
def test_number_suffix_is_turkish_only(monkeypatch):
    monkeypatch.setattr(coach, "speech_language", lambda: "en")
    assert coach.ek(7) == "7"


def test_load_flights_keeps_the_newest_and_skips_broken_files(tmp_path):
    for name, body in [("2026-01-01.json", {"n": 1}), ("2026-01-02.json", {"n": 2}), ("2026-01-03.json", {"n": 3}),
                       ("2026-01-04.json", None), ("notes.json", {"n": 99})]:
        (tmp_path / name).write_text("{broken" if body is None else json.dumps(body), encoding="utf-8")
    assert coach.load_flights(tmp_path) == [{"n": 1}, {"n": 2}, {"n": 3}]
    assert coach.load_flights(tmp_path, limit=2) == [{"n": 3}]  # the last two files, one of them broken


def test_load_flights_defaults_to_the_flights_folder():
    from alice.sims.flight import flights_dir

    flights_dir().mkdir(parents=True, exist_ok=True)
    (flights_dir() / "2026-02-01.json").write_text('{"aircraft": "su_27"}', encoding="utf-8")
    assert coach.load_flights() == [{"aircraft": "su_27"}]


def test_six_pattern_when_not_low_and_turning(english):
    ctxs = [ctx(six=True) for _ in range(4)] + [ctx() for _ in range(6)]
    assert coach.patterns(ctxs) == {"six": "In 4 of your last 10 deaths an enemy was behind you before you went down. "
                                           "Check your six more often."}


def test_sam_pattern_is_certain_only_when_every_killer_was_seen(english):
    seen = [ctx(sam=True, killer=f"Pantsir {i}") for i in range(4)] + [ctx() for _ in range(6)]
    assert coach.patterns(seen)["sam"] == ("4 of your last 10 deaths were to air defences. When you enter the range, "
                                           "go low or get out at once.")
    unseen = [ctx(sam=True, killer="Tor M1"), ctx(sam=True), ctx(sam=True), ctx(sam=True)] + [ctx()] * 6
    assert "happened inside air defence range" in coach.patterns(unseen)["sam"]


def test_killer_pattern_names_the_most_frequent_shooter(english):
    ctxs = [ctx(killer="F-16C")] * 5 + [ctx(killer="MiG-29")] * 2 + [ctx()] * 3
    assert coach.patterns(ctxs) == {"killer": "In 5 of your last 10 deaths F-16C shot you."}
    rare = [ctx(killer="F-16C")] * 2 + [ctx(killer="MiG-29")] * 2 + [ctx()] * 6
    assert coach.patterns(rare) == {}


def test_contexts_keep_only_the_last_deaths():
    def flight(end):
        return {"touchdown_vv_ms": None, "aircraft": "a",
                "series": {"wall": [end], "alt_ft": [100], "g": [1], "ias_kt": [200]}}

    out = coach.contexts([flight(float(i)) for i in range(5)], [], last=2)
    assert [c["end"] for c in out] == [3.0, 4.0]


# --------------------------------------------------------------------------------------------- kneeboard notes
def test_notes_are_added_listed_and_cleared():
    assert kb.load_notes() == []
    kb.add_note("  Tanker on 251.0  ")
    notes = kb.add_note("Bingo 2.4")
    assert [n["text"] for n in notes] == ["Tanker on 251.0", "Bingo 2.4"]
    assert kb.load_notes() == notes
    kb.clear_notes()
    assert kb.load_notes() == []
    kb.clear_notes()  # already gone: no error


@pytest.mark.parametrize("content", ['{"time": "10:00"}', '"text"', "42", "null"])
def test_a_notes_file_that_is_not_a_list_gives_no_notes(content):
    kb.notes_path().parent.mkdir(parents=True, exist_ok=True)
    kb.notes_path().write_text(content, encoding="utf-8")
    assert kb.load_notes() == []
    assert [n["text"] for n in kb.add_note("hello")] == ["hello"]  # used to raise TypeError


def test_notes_without_text_are_skipped_and_time_is_filled_in():
    kb.notes_path().parent.mkdir(parents=True, exist_ok=True)
    kb.notes_path().write_text(json.dumps([{"time": "10:00"}, "junk", {"text": "kept"}, {"time": 5, "text": "x"}]),
                               encoding="utf-8")
    notes = kb.load_notes()
    assert notes == [{"time": "", "text": "kept"}, {"time": "5", "text": "x"}]
    assert len(kb.render(None, notes)) == 1  # used to raise KeyError on the entry without text


# -------------------------------------------------------------------------------------------------- pages
@pytest.fixture
def drawn(monkeypatch):
    """Every string drawn on any page, in order."""
    from PIL import ImageDraw

    out, real = [], ImageDraw.ImageDraw.text

    def spy(self, xy, text, *a, **k):
        out.append(text)
        return real(self, xy, text, *a, **k)

    monkeypatch.setattr(ImageDraw.ImageDraw, "text", spy)
    return out


def test_font_falls_back_to_the_default_font(monkeypatch):
    from PIL import ImageFont

    real = ImageFont.truetype

    def missing(font, *a, **k):
        if isinstance(font, str):  # every named font is missing; load_default's own bytes still load
            raise OSError(font)
        return real(font, *a, **k)

    monkeypatch.setattr(ImageFont, "truetype", missing)
    assert kb._font(20) is not None
    calls = []

    def old_default(*a):
        calls.append(a)
        if a:
            raise TypeError("load_default() takes no arguments")  # Pillow before 10.1
        return "default"

    monkeypatch.setattr(ImageFont, "load_default", old_default)
    assert kb._font(20, mono=True) == "default" and calls == [(20,), ()]


def test_wrap_breaks_on_width_and_keeps_long_words():
    page = kb.Page("t")
    font = kb._font(26)
    words = " ".join(["word"] * 60)
    lines = kb._wrap(page.d, words, font, 300)
    assert len(lines) > 1 and " ".join(lines) == words
    assert all(page.d.textlength(ln, font=font) <= 300 for ln in lines)
    assert kb._wrap(page.d, "x" * 200, font, 100) == ["x" * 200]
    assert kb._wrap(page.d, "   ", font, 100) == []


def test_line_and_row_report_a_full_page():
    page = kb.Page("t")
    while page.line("filler"):
        pass
    assert page.line("more") is False and page.row(["a"], [40]) is False


def test_a_note_that_crosses_a_page_break_is_drawn_once(drawn):
    long_note = {"time": "11:00", "text": " ".join(f"word{i}" for i in range(60))}
    for k in range(20, 26):  # the long note lands at different places near the end of the first page
        drawn.clear()
        pages = kb.render(None, [{"time": f"10:{i:02d}", "text": "short note"} for i in range(k)] + [long_note])
        assert len(pages) == 2
        assert sum(t.startswith("11:00") for t in drawn) == 1, k  # its first line used to appear on both pages
        assert sum("word59" in t for t in drawn) == 1


def test_briefing_is_cut_where_the_page_ends(drawn):
    mission = MissionInfo(name="Strike", aircraft="F-16C", group="Viper 1", frequency_mhz=None,
                          description="\n".join(f"Paragraph {i}" for i in range(60)) + "\n\n")
    pages = kb.render(mission, [])
    assert len(pages) == 2
    assert "Paragraph 0" in drawn and "Paragraph 59" not in drawn
    assert not any("MHz" in t for t in drawn)  # no group frequency in this mission


def test_long_waypoint_list_continues_on_a_new_page(drawn):
    wps = [Waypoint(name=f"WP{i}", x=i * 1852.0 * 10, y=0.0, alt_ft=15000.0) for i in range(40)]
    mission = MissionInfo(name="Ferry", aircraft="F-16C", group="Viper 1", frequency_mhz=251.0, waypoints=wps)
    pages = kb.render(mission, [{"time": "10:00", "text": "note"}])
    assert len(pages) == 3  # waypoints, waypoints (continued), notes
    assert drawn.count("WP39") == 1 and drawn.count("WP0") == 1
    assert sum(t.endswith("MHz") for t in drawn) == 1 and "10.0 nm" in drawn and "000°" in drawn


def test_write_replaces_old_pages_in_every_folder(tmp_path):
    games = [tmp_path / "DCS", tmp_path / "DCS.openbeta"]
    dirs = kb.kneeboard_dirs(games)
    assert dirs == [games[0] / "Kneeboard", games[1] / "Kneeboard"]
    dirs[0].mkdir(parents=True)
    for name in ("ALICE_01.png", "ALICE_02.png", "ALICE_03.png", "mine.png"):
        (dirs[0] / name).write_bytes(b"old")
    pages = kb.render(None, [{"time": "10:00", "text": "one"}])
    written = kb.write(pages, dirs)
    assert written == [dirs[0] / "ALICE_01.png", dirs[1] / "ALICE_01.png"]
    assert sorted(p.name for p in dirs[0].iterdir()) == ["ALICE_01.png", "mine.png"]
    assert (dirs[0] / "ALICE_01.png").read_bytes()[:4] == b"\x89PNG"
    cleared = kb.write([], [dirs[1]])
    assert cleared == [] and not list(dirs[1].glob("ALICE_*.png"))
