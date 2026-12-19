"""notes, report, weather, media and youtube tools: every branch, offline, with the extras modules faked."""

from __future__ import annotations

import time
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

import alice.tools.desktop as desktop
from alice.extras import brief, media, notes, nowplaying, report
from alice.tools import extras
from alice.tools.base import COMPUTER, DANGER, READ, ToolContext, ToolError
from alice.tools.extras import Media, Notes, Report, Weather, YouTube


@pytest.fixture
def ctx(tmp_path):
    return ToolContext(cwd=tmp_path, config=SimpleNamespace(data={"brief": {"city": "Ankara"}}, agent={}))


# ---------------------------------------------------------------- notes


def test_notes_add_saves_the_text_and_needs_text(ctx):
    with pytest.raises(ToolError, match="text is required"):
        Notes().run(ctx, action="add", text="   ")
    assert Notes().run(ctx, action="add", text="buy milk").text == "note taken"
    assert [n.text for n in notes.all_notes()] == ["buy milk"]


def test_notes_risk_is_always_read():
    assert Notes().risk_for({"action": "undo"}) == READ


def test_notes_undo_removes_the_last_note(ctx):
    notes.add("first")
    notes.add("second")
    text = Notes().run(ctx, action="undo").text
    assert text == "deleted: second"
    assert [n.text for n in notes.all_notes()] == ["first"]


def test_notes_undo_with_no_notes(ctx):
    res = Notes().run(ctx, action="undo")
    assert not res.is_error and res.text == "no note to delete"


def test_notes_search_by_words_and_dates(ctx):
    now = time.time()
    notes.add("dentist on friday", ts=now - 3 * 86400)
    notes.add("call the dentist", ts=now - 3600)
    notes.add("buy bread", ts=now - 60)
    assert Notes().run(ctx, action="search", query="dentist").text.count("dentist") == 2
    recent = Notes().run(ctx, action="search", query="dentist", since="1d").text
    assert "call the dentist" in recent and "friday" not in recent
    assert Notes().run(ctx, action="search", query="pizza").text == "note not found"


def test_notes_bad_date_is_a_tool_error(ctx):
    with pytest.raises(ToolError, match="could not understand the time"):
        Notes().run(ctx, action="search", since="next blue moon")


def test_notes_list_ignores_the_query_and_keeps_the_last_twenty(ctx):
    for i in range(25):
        notes.add(f"note {i}", ts=1_700_000_000 + i)
    lines = Notes().run(ctx, action="list", query="note 3").text.splitlines()
    assert len(lines) == 20
    assert lines[0].endswith("note 5") and lines[-1].endswith("note 24")


def test_notes_search_shows_at_most_fifty(ctx):
    for i in range(60):
        notes.add(f"item {i}", ts=1_700_000_000 + i)
    lines = Notes().run(ctx, action="search", query="item").text.splitlines()
    assert len(lines) == 50 and lines[0].endswith("item 10")


# ---------------------------------------------------------------- report


def test_report_morning_gathers_with_the_brief_settings(ctx, monkeypatch):
    import alice.core.schedule as schedule
    import alice.tools.core as tools_core

    seen: dict[str, Any] = {}
    monkeypatch.setattr(tools_core, "_store", lambda c: "STORE")
    monkeypatch.setattr(schedule, "TaskStore", lambda: "TASKS")

    def gather(cfg, store, tasks, config=None):
        seen.update(cfg=cfg, store=store, tasks=tasks, config=config)
        return {"data": 1}

    monkeypatch.setattr(brief, "gather", gather)
    monkeypatch.setattr(brief, "render", lambda d: f"rendered {d}")
    assert Report().run(ctx, kind="morning").text == "rendered {'data': 1}"
    # The whole config goes along so the brief can add today's Google Calendar (#1261).
    assert seen == {"cfg": {"city": "Ankara"}, "store": "STORE", "tasks": "TASKS", "config": ctx.config}


def test_report_pc_builds_text_and_html(ctx, monkeypatch, tmp_path):
    import alice.tools.core as tools_core

    built: list[int] = []
    monkeypatch.setattr(tools_core, "_store", lambda c: "STORE")
    monkeypatch.setattr(report, "build", lambda store, days: built.append(days) or {"days": days})
    monkeypatch.setattr(report, "text", lambda r: f"PC over {r['days']} days")
    monkeypatch.setattr(report, "save_html", lambda r: tmp_path / "pc.html")
    text = Report().run(ctx, kind="pc", days=3).text
    assert built == [3]
    assert text.startswith("PC over 3 days\n") and text.endswith(str(tmp_path / "pc.html"))


# ---------------------------------------------------------------- weather


def test_weather_uses_the_city_or_the_configured_one(ctx, monkeypatch):
    calls: list[tuple[str, bool]] = []
    monkeypatch.setattr(brief, "weather", lambda city, auto=False: calls.append((city, auto)) or f"sunny in {city}")
    assert Weather().run(ctx, city="İzmir").text == "sunny in İzmir"
    assert Weather().run(ctx).text == "sunny in Ankara"
    assert Weather().run(ToolContext(cwd=ctx.cwd, config=SimpleNamespace(data={}))).text == "sunny in "
    assert calls == [("İzmir", True), ("Ankara", True), ("", True)]


# ---------------------------------------------------------------- media


@pytest.fixture
def fake_media(monkeypatch):
    log: list[tuple] = []
    monkeypatch.setattr(media, "set_volume", lambda p: log.append(("set_volume", p)) or f"volume {p}")
    monkeypatch.setattr(media, "pause_in", lambda m: log.append(("pause_in", m)) or f"pause in {m}")
    monkeypatch.setattr(media, "shutdown_in", lambda m: log.append(("shutdown_in", m)) or f"shutdown in {m}")
    monkeypatch.setattr(media, "cancel_shutdown", lambda: log.append(("cancel",)) or "cancelled")
    monkeypatch.setattr(media, "key", lambda a, t=1: log.append(("key", a, t)) or f"key {a} x{t}")
    monkeypatch.setattr(nowplaying, "now", lambda: {"title": "Yellow"})
    monkeypatch.setattr(nowplaying, "describe", lambda n: f"playing {n['title']}" if n else "nothing")
    monkeypatch.setattr(nowplaying, "control", lambda a: log.append(("control", a)) or False)
    monkeypatch.setattr(time, "sleep", lambda s: log.append(("sleep", s)))
    return log


def test_media_risk_marks_shutdown_dangerous():
    assert Media().risk_for({"action": "shutdown_in"}) == DANGER
    assert Media().risk_for({"action": "next"}) == COMPUTER


def test_media_set_volume(ctx, fake_media):
    with pytest.raises(ToolError, match="percent is required"):
        Media().run(ctx, action="set_volume")
    assert Media().run(ctx, action="set_volume", percent=0).text == "volume 0"


@pytest.mark.parametrize("action", ["pause_in", "shutdown_in"])
@pytest.mark.parametrize("minutes", [None, 0, -3])
def test_media_timers_need_positive_minutes(ctx, fake_media, action, minutes):
    with pytest.raises(ToolError, match="minutes is required"):
        Media().run(ctx, action=action, minutes=minutes)
    assert fake_media == []


def test_media_timers_and_cancel(ctx, fake_media):
    assert Media().run(ctx, action="pause_in", minutes=30).text == "pause in 30"
    assert Media().run(ctx, action="shutdown_in", minutes=1.5).text == "shutdown in 1.5"
    assert Media().run(ctx, action="cancel_shutdown").text == "cancelled"
    assert fake_media == [("pause_in", 30), ("shutdown_in", 1.5), ("cancel",)]


def test_media_now(ctx, fake_media):
    assert Media().run(ctx, action="now").text == "playing Yellow"


def test_media_control_goes_to_the_playing_app_and_reports(ctx, fake_media, monkeypatch):
    monkeypatch.setattr(nowplaying, "control", lambda a: fake_media.append(("control", a)) or True)
    assert Media().run(ctx, action="next").text == "done; now: playing Yellow"
    assert fake_media == [("control", "next"), ("sleep", 0.7)]


def test_media_control_falls_back_to_the_media_key(ctx, fake_media):
    assert Media().run(ctx, action="play_pause").text == "key play_pause x1"
    assert ("control", "play_pause") in fake_media


def test_media_volume_keys_use_times_others_press_once(ctx, fake_media):
    assert Media().run(ctx, action="volume_up", times=3).text == "key volume_up x3"
    assert Media().run(ctx, action="mute", times=9).text == "key mute x1"


# ---------------------------------------------------------------- youtube search


def _yt_page(*videos: tuple[str, str]) -> str:
    return "".join(f'"videoRenderer":{{"videoId":"{vid}","x":1,"title":{{"runs":[{{"text":"{title}"}}]}}}}'
                   for vid, title in videos)


def _client(html: str, seen: list[httpx.Request] | None = None) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        return httpx.Response(200, text=html)

    return httpx.Client(transport=httpx.MockTransport(handler))


@pytest.fixture(autouse=True)
def _empty_cache(monkeypatch):
    monkeypatch.setattr(extras, "_YT_CACHE", {})


def test_youtube_search_parses_titles_and_skips_duplicates():
    seen: list[httpx.Request] = []
    html = _yt_page(("aaaaaaaaaaa", "Coldplay \\u2013 Yellow"), ("aaaaaaaaaaa", "dupe"), ("bbbbbbbbbbb", 'Say \\"Hi\\"'),
                    ("ccccccccccc", "Bad \\x escape"))
    hits = extras.youtube_search("Coldplay Yellow", client=_client(html, seen))
    assert hits == [("Coldplay – Yellow", "aaaaaaaaaaa"), ('Say "Hi"', "bbbbbbbbbbb"),
                    ("Bad \\x escape", "ccccccccccc")]
    (req,) = seen
    assert req.url.params["search_query"] == "Coldplay Yellow" and req.url.params["hl"] == "tr"
    assert req.url.params["gl"] == "TR"
    assert "Mozilla" in req.headers["user-agent"]


def test_youtube_search_stops_at_the_limit_and_caches(monkeypatch):
    html = _yt_page(*[(f"{c * 11}", f"v{c}") for c in "abcdef"])
    assert len(extras.youtube_search("q", limit=2, client=_client(html))) == 2
    # The cache is used only without a client of the caller's own; the shared one is never opened.
    made: list[Any] = []
    monkeypatch.setattr(extras.httpx, "Client", lambda **kw: made.append(kw) or pytest.fail("cache missed"))
    assert extras.youtube_search("  Q ", limit=1) == [("va", "aaaaaaaaaaa")]
    assert made == []


def test_youtube_search_expired_cache_fetches_again_and_closes_its_client(monkeypatch):
    extras._YT_CACHE["q"] = (time.monotonic() - 601, [("old", "zzzzzzzzzzz")])
    closed: list[bool] = []
    html = _yt_page(("nnnnnnnnnnn", "new"))

    class OwnClient:
        def __init__(self, **kw):
            self.kw = kw

        def get(self, url, params=None, headers=None):
            return httpx.Response(200, text=html)

        def close(self):
            closed.append(True)

    monkeypatch.setattr(extras.httpx, "Client", OwnClient)
    assert extras.youtube_search("q") == [("new", "nnnnnnnnnnn")]
    assert closed == [True]


def test_youtube_search_closes_its_own_client_on_error(monkeypatch):
    closed: list[bool] = []

    class Broken:
        def __init__(self, **kw):
            pass

        def get(self, *a, **k):
            raise httpx.ConnectError("offline")

        def close(self):
            closed.append(True)

    monkeypatch.setattr(extras.httpx, "Client", Broken)
    with pytest.raises(httpx.ConnectError):
        extras.youtube_search("q")
    assert closed == [True]


def test_youtube_search_with_no_results_is_not_cached():
    assert extras.youtube_search("nothing", client=_client("<html></html>")) == []
    assert extras._YT_CACHE == {}


@pytest.mark.parametrize(("url", "seconds", "expected"), [
    ("https://www.youtube.com/watch?v=abc", 120, "https://www.youtube.com/watch?v=abc&t=120"),
    ("https://www.youtube.com/watch?v=abc&t=30s", 5, "https://www.youtube.com/watch?v=abc&t=5"),
    ("https://www.youtube.com/watch?t=30&v=abc", 7, "https://www.youtube.com/watch?v=abc&t=7"),
    ("https://youtu.be/abc", -4, "https://youtu.be/abc?t=0"),
    ("https://youtu.be/abc?t=9", 60, "https://youtu.be/abc?t=60"),
])
def test_with_time(url, seconds, expected):
    assert extras.with_time(url, seconds) == expected


# ---------------------------------------------------------------- youtube tool


@pytest.fixture
def tab(monkeypatch):
    state: dict[str, Any] = {"url": "", "opened": []}
    monkeypatch.setattr(desktop, "current_tab_url", lambda: state["url"])
    monkeypatch.setattr(desktop, "navigate_tab", lambda url, new_tab=True: state["opened"].append((url, new_tab))
                        or f"opened {url}")
    return state


def test_youtube_risk():
    assert YouTube().risk_for({"action": "search"}) == READ
    assert YouTube().risk_for({"action": "play"}) == COMPUTER


def test_youtube_seek_needs_seconds_and_a_video(ctx, tab):
    with pytest.raises(ToolError, match="seek needs at"):
        YouTube().run(ctx, action="seek")
    with pytest.raises(ToolError, match="could not read the address"):
        YouTube().run(ctx, action="seek", at=10)
    tab["url"] = "https://example.com/" + "x" * 200
    with pytest.raises(ToolError, match="no YouTube video in the front tab") as e:
        YouTube().run(ctx, action="seek", at=10)
    assert "x" * 60 in str(e.value) and "x" * 61 not in str(e.value)  # the address is cut at 80 characters


def test_youtube_seek_moves_the_front_tab(ctx, tab):
    tab["url"] = "https://www.youtube.com/watch?v=abc&t=5"
    assert YouTube().run(ctx, action="seek", at=120).text == "opened https://www.youtube.com/watch?v=abc&t=120"
    assert tab["opened"] == [("https://www.youtube.com/watch?v=abc&t=120", False)]
    YouTube().run(ctx, action="seek", at=3, url="https://youtu.be/xyz")
    assert tab["opened"][-1] == ("https://youtu.be/xyz?t=3", False)


def test_youtube_search_and_play_need_a_query(ctx, tab):
    for action in ("search", "play"):
        with pytest.raises(ToolError, match="query is required"):
            YouTube().run(ctx, action=action)


def test_youtube_network_error_is_a_tool_error(ctx, tab, monkeypatch):
    def boom(q):
        raise httpx.ConnectTimeout("slow")

    monkeypatch.setattr(extras, "youtube_search", boom)
    with pytest.raises(ToolError, match="could not reach YouTube: ConnectTimeout"):
        YouTube().run(ctx, action="search", query="x")


def test_youtube_no_hits(ctx, tab, monkeypatch):
    monkeypatch.setattr(extras, "youtube_search", lambda q: [])
    assert YouTube().run(ctx, action="play", query="x").text == "video not found"
    assert tab["opened"] == []


@pytest.fixture
def hits(monkeypatch):
    found = [("First", "aaaaaaaaaaa"), ("Second", "bbbbbbbbbbb"), ("Third", "ccccccccccc")]
    monkeypatch.setattr(extras, "youtube_search", lambda q: found)
    return found


def test_youtube_search_lists_without_opening(ctx, tab, hits):
    text = YouTube().run(ctx, action="search", query="x").text
    assert text.splitlines()[0] == "1. First — https://www.youtube.com/watch?v=aaaaaaaaaaa"
    assert text.splitlines()[2].startswith("3. Third")
    assert tab["opened"] == []


@pytest.mark.parametrize(("index", "vid"), [(None, "aaaaaaaaaaa"), (2, "bbbbbbbbbbb"), (99, "ccccccccccc"),
                                            (-5, "aaaaaaaaaaa")])
def test_youtube_play_picks_the_index_clamped(ctx, tab, hits, index, vid):
    text = YouTube().run(ctx, action="play", query="x", index=index).text  # type: ignore[arg-type]
    assert tab["opened"] == [(f"https://www.youtube.com/watch?v={vid}", True)]
    assert text.startswith("playing: ")


def test_youtube_play_from_a_query_at_a_second(ctx, tab, hits):
    YouTube().run(ctx, action="play", query="x", at=90)
    assert tab["opened"] == [("https://www.youtube.com/watch?v=aaaaaaaaaaa&t=90", True)]


def test_youtube_play_a_url_directly(ctx, tab, monkeypatch):
    monkeypatch.setattr(extras, "youtube_search", lambda q: pytest.fail("no search for a url"))
    text = YouTube().run(ctx, action="play", url="https://youtu.be/xyz", at=30).text
    assert text == "playing: https://youtu.be/xyz. opened https://youtu.be/xyz?t=30"


def test_tools_are_registered():
    assert [t.name for t in extras.TOOLS] == ["notes", "report", "weather", "media", "youtube"]


def _at(day: str, clock: str) -> float:
    from datetime import datetime

    return datetime.fromisoformat(f"{day}T{clock}").timestamp()


@pytest.mark.parametrize("until", ["2026-10-08", " 2026-10-08 "])
def test_notes_until_a_date_includes_that_whole_day(ctx, until):
    # "Notes from October 8" (since and until both the date) used to find nothing: until meant 00:00 of that day.
    notes.add("morning standup", ts=_at("2026-10-08", "09:30"))
    notes.add("late idea", ts=_at("2026-10-08", "23:59"))
    notes.add("next day", ts=_at("2026-10-09", "00:00:01"))
    text = Notes().run(ctx, action="search", since="2026-10-08", until=until).text
    assert "morning standup" in text and "late idea" in text
    assert "next day" not in text


@pytest.mark.parametrize("word", ["yesterday", "dün"])
def test_notes_until_yesterday_includes_yesterday_evening(ctx, word):
    from datetime import datetime, timedelta

    midnight = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    notes.add("yesterday evening", ts=(midnight - timedelta(hours=2)).timestamp())
    notes.add("this morning", ts=(midnight + timedelta(minutes=1)).timestamp())
    text = Notes().run(ctx, action="search", since=word, until=word).text
    assert "yesterday evening" in text and "this morning" not in text


def test_notes_until_an_exact_time_stays_exact(ctx):
    notes.add("before", ts=_at("2026-10-08", "19:00"))
    notes.add("after", ts=_at("2026-10-08", "21:00"))
    text = Notes().run(ctx, action="search", until="2026-10-08T20:00").text
    assert "before" in text and "after" not in text
