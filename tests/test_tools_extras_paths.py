"""Paths of alice/tools/extras.py the other tests leave out: the notes tool, the media timers and volume, the
YouTube tool's error and seek paths, and the search parser's edge cases."""

from __future__ import annotations

import time
from types import SimpleNamespace

import httpx
import pytest

from alice.extras import media, notes, nowplaying
from alice.tools import desktop, extras
from alice.tools.base import COMPUTER, DANGER, READ, ToolContext, ToolError


@pytest.fixture
def ctx(tmp_path):
    return ToolContext(cwd=tmp_path, config=SimpleNamespace(data={}))


@pytest.fixture(autouse=True)
def fresh_cache():
    extras._YT_CACHE.clear()
    yield
    extras._YT_CACHE.clear()


# ----------------------------------------------------------------------------------------------- notes
def test_notes_are_always_read_risk():
    assert extras.Notes().risk_for({"action": "add"}) == READ


def test_notes_add_list_search_and_undo(ctx):
    tool = extras.Notes()
    assert tool.run(ctx, "add", text="süt al").text == "note taken"
    assert tool.run(ctx, "add", text="Ali'yi ara").text == "note taken"
    listed = tool.run(ctx, "list").text
    assert "süt al" in listed and "Ali'yi ara" in listed
    found = tool.run(ctx, "search", query="süt").text
    assert "süt al" in found and "Ali" not in found
    assert tool.run(ctx, "undo").text == "silindi: Ali'yi ara"
    assert [n.text for n in notes.all_notes()] == ["süt al"]


def test_notes_add_needs_text(ctx):
    with pytest.raises(ToolError, match="text is required"):
        extras.Notes().run(ctx, "add", text="   ")


def test_notes_undo_with_nothing_to_delete(ctx):
    assert extras.Notes().run(ctx, "undo").text == "silinecek not yok"


def test_notes_search_with_nothing_found(ctx):
    assert extras.Notes().run(ctx, "search", query="yok").text == "note not found"


def test_notes_bad_time_is_a_tool_error(ctx):
    with pytest.raises(ToolError):
        extras.Notes().run(ctx, "search", since="geçen bayram")


def test_notes_date_range(ctx):
    now = time.time()
    notes.add("eski", ts=now - 10 * 86400)
    notes.add("yeni", ts=now - 3600)
    out = extras.Notes().run(ctx, "search", since="7d").text
    assert "yeni" in out and "eski" not in out


def test_notes_list_shows_last_twenty(ctx):
    for i in range(25):
        notes.add(f"not {i:02d}", ts=1000.0 + i)
    lines = extras.Notes().run(ctx, "list").text.splitlines()
    assert len(lines) == 20 and lines[0].endswith("not 05") and lines[-1].endswith("not 24")


def test_notes_search_shows_at_most_fifty(ctx):
    for i in range(60):
        notes.add(f"kelime {i:02d}", ts=1000.0 + i)
    lines = extras.Notes().run(ctx, "search", query="kelime").text.splitlines()
    assert len(lines) == 50 and lines[-1].endswith("kelime 59")


# ----------------------------------------------------------------------------------------------- media
@pytest.fixture
def fake_media(monkeypatch):
    calls = []
    monkeypatch.setattr(media, "set_volume", lambda p: calls.append(("set_volume", p)) or f"volume {p}%")
    monkeypatch.setattr(media, "pause_in", lambda m: calls.append(("pause_in", m)) or "pausing")
    monkeypatch.setattr(media, "shutdown_in", lambda m: calls.append(("shutdown_in", m)) or "shutting down")
    monkeypatch.setattr(media, "cancel_shutdown", lambda: calls.append(("cancel",)) or "cancelled")
    monkeypatch.setattr(media, "key", lambda a, n=1: calls.append(("key", a, n)) or "pressed")
    return calls


def test_media_risk():
    assert extras.Media().risk_for({"action": "shutdown_in"}) == DANGER
    assert extras.Media().risk_for({"action": "mute"}) == COMPUTER


def test_media_set_volume(ctx, fake_media):
    assert extras.Media().run(ctx, "set_volume", percent=40).text == "volume 40%"
    assert fake_media == [("set_volume", 40)]


def test_media_set_volume_needs_percent(ctx, fake_media):
    with pytest.raises(ToolError, match="percent is required"):
        extras.Media().run(ctx, "set_volume")
    assert fake_media == []


def test_media_set_volume_zero_is_allowed(ctx, fake_media):
    extras.Media().run(ctx, "set_volume", percent=0)
    assert fake_media == [("set_volume", 0)]


@pytest.mark.parametrize("action, out", [("pause_in", "pausing"), ("shutdown_in", "shutting down")])
def test_media_timers(ctx, fake_media, action, out):
    assert extras.Media().run(ctx, action, minutes=15).text == out
    assert fake_media == [(action, 15)]


@pytest.mark.parametrize("minutes", [None, 0, -5])
@pytest.mark.parametrize("action", ["pause_in", "shutdown_in"])
def test_media_timers_need_positive_minutes(ctx, fake_media, action, minutes):
    with pytest.raises(ToolError, match="minutes is required"):
        extras.Media().run(ctx, action, minutes=minutes)
    assert fake_media == []


def test_media_cancel_shutdown(ctx, fake_media):
    assert extras.Media().run(ctx, "cancel_shutdown").text == "cancelled"


def test_media_falls_back_to_a_key_press_when_no_player_answers(ctx, fake_media, monkeypatch):
    monkeypatch.setattr(nowplaying, "control", lambda action: False)
    assert extras.Media().run(ctx, "next").text == "pressed"
    assert extras.Media().run(ctx, "volume_up", times=3).text == "pressed"
    assert fake_media == [("key", "next", 1), ("key", "volume_up", 3)]


# --------------------------------------------------------------------------------------- youtube_search
def page(*items: tuple[str, str]) -> str:
    return "".join(
        f'"videoRenderer":{{"videoId":"{vid}","x":1,"title":{{"runs":[{{"text":"{title}"}}]}}' for vid, title in items
    )


def client_for(text: str, seen: list | None = None) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        return httpx.Response(200, text=text)

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_search_keeps_a_title_that_is_not_valid_json():
    with client_for(page(("aaaaaaaaaaa", "Kırık \\x kaçış"))) as c:
        assert extras.youtube_search("q", client=c) == [("Kırık \\x kaçış", "aaaaaaaaaaa")]


def test_search_stops_at_limit_and_skips_duplicates():
    items = [("aaaaaaaaaaa", "A"), ("aaaaaaaaaaa", "A tekrar"), ("bbbbbbbbbbb", "B"), ("ccccccccccc", "C")]
    with client_for(page(*items)) as c:
        assert extras.youtube_search("q", limit=2, client=c) == [("A", "aaaaaaaaaaa"), ("B", "bbbbbbbbbbb")]


def test_search_sends_turkish_locale_and_query():
    seen: list = []
    with client_for(page(("aaaaaaaaaaa", "A")), seen) as c:
        extras.youtube_search("Barış Manço", client=c)
    url = seen[0].url
    assert url.host == "www.youtube.com" and url.params["search_query"] == "Barış Manço"
    assert url.params["hl"] == "tr" and url.params["gl"] == "TR"


def test_search_with_no_results_is_not_cached():
    with client_for("<html>bot check</html>") as c:
        assert extras.youtube_search("q", client=c) == []
    assert extras._YT_CACHE == {}


def test_search_closes_its_own_client(monkeypatch):
    closed = []

    class OwnClient:
        def __init__(self, **kw):
            assert kw["timeout"] == 8 and kw["follow_redirects"] is True

        def get(self, url, params=None, headers=None):
            return SimpleNamespace(text=page(("aaaaaaaaaaa", "A")))

        def close(self):
            closed.append(True)

    monkeypatch.setattr(extras.httpx, "Client", OwnClient)
    assert extras.youtube_search("q") == [("A", "aaaaaaaaaaa")]
    assert closed == [True]


def test_search_closes_its_own_client_on_error(monkeypatch):
    closed = []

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


@pytest.mark.parametrize(
    "url, seconds, out",
    [
        ("https://www.youtube.com/watch?v=abc", 120, "https://www.youtube.com/watch?v=abc&t=120"),
        ("https://www.youtube.com/watch?v=abc&t=30s", 90, "https://www.youtube.com/watch?v=abc&t=90"),
        ("https://www.youtube.com/watch?v=abc&t=30&list=x", 5, "https://www.youtube.com/watch?v=abc&list=x&t=5"),
        ("https://youtu.be/abc", 60, "https://youtu.be/abc?t=60"),
        ("https://youtu.be/abc?t=10", -4, "https://youtu.be/abc?t=0"),
    ],
)
def test_with_time(url, seconds, out):
    assert extras.with_time(url, seconds) == out


# --------------------------------------------------------------------------------------------- youtube
@pytest.fixture
def browser(monkeypatch):
    state = SimpleNamespace(url="", opened=[])

    def navigate(target, title=None, new_tab=None):
        state.opened.append((target, new_tab))
        return "opened"

    monkeypatch.setattr(desktop, "current_tab_url", lambda title=None: state.url)
    monkeypatch.setattr(desktop, "navigate_tab", navigate)
    return state


def test_youtube_risk():
    assert extras.YouTube().risk_for({"action": "search"}) == READ
    assert extras.YouTube().risk_for({"action": "play"}) == COMPUTER


def test_seek_needs_at(ctx, browser):
    with pytest.raises(ToolError, match="seek needs at"):
        extras.YouTube().run(ctx, "seek")


@pytest.mark.parametrize("url, shown", [("https://example.com/page", "example.com"), ("", "could not read")])
def test_seek_without_a_youtube_tab(ctx, browser, url, shown):
    browser.url = url
    with pytest.raises(ToolError, match=shown):
        extras.YouTube().run(ctx, "seek", at=60)
    assert browser.opened == []


def test_seek_moves_the_front_video_in_the_same_tab(ctx, browser):
    browser.url = "https://www.youtube.com/watch?v=abc&t=10s"
    assert extras.YouTube().run(ctx, "seek", at=120).text == "opened"
    assert browser.opened == [("https://www.youtube.com/watch?v=abc&t=120", False)]


def test_seek_with_a_given_short_url(ctx, browser):
    extras.YouTube().run(ctx, "seek", url="https://youtu.be/abc", at=30)
    assert browser.opened == [("https://youtu.be/abc?t=30", False)]


@pytest.mark.parametrize("action", ["search", "play"])
def test_search_and_play_need_a_query(ctx, browser, action):
    with pytest.raises(ToolError, match="query is required"):
        extras.YouTube().run(ctx, action)


def test_youtube_unreachable_is_a_tool_error(ctx, browser, monkeypatch):
    def offline(q):
        raise httpx.ConnectTimeout("slow")

    monkeypatch.setattr(extras, "youtube_search", offline)
    with pytest.raises(ToolError, match="could not reach YouTube: ConnectTimeout"):
        extras.YouTube().run(ctx, "play", query="kedi")


def test_youtube_nothing_found(ctx, browser, monkeypatch):
    monkeypatch.setattr(extras, "youtube_search", lambda q: [])
    assert extras.YouTube().run(ctx, "search", query="kedi").text == "video not found"
    assert browser.opened == []


def test_search_lists_without_opening(ctx, browser, monkeypatch):
    monkeypatch.setattr(extras, "youtube_search", lambda q: [("A", "aaaaaaaaaaa"), ("B", "bbbbbbbbbbb")])
    out = extras.YouTube().run(ctx, "search", query="kedi").text
    assert out.splitlines() == [
        "1. A — https://www.youtube.com/watch?v=aaaaaaaaaaa",
        "2. B — https://www.youtube.com/watch?v=bbbbbbbbbbb",
    ]
    assert browser.opened == []


@pytest.mark.parametrize(
    "index, vid", [(2, "bbbbbbbbbbb"), (0, "aaaaaaaaaaa"), (9, "bbbbbbbbbbb"), (None, "aaaaaaaaaaa")]
)
def test_play_picks_the_index_within_range(ctx, browser, monkeypatch, index, vid):
    monkeypatch.setattr(extras, "youtube_search", lambda q: [("A", "aaaaaaaaaaa"), ("B", "bbbbbbbbbbb")])
    extras.YouTube().run(ctx, "play", query="kedi", index=index)
    assert browser.opened == [(f"https://www.youtube.com/watch?v={vid}", None)]


def test_play_a_direct_url_with_a_start_time(ctx, browser):
    out = extras.YouTube().run(ctx, "play", url="https://www.youtube.com/watch?v=abc", at=75).text
    assert out == "playing: https://www.youtube.com/watch?v=abc. opened"
    assert browser.opened == [("https://www.youtube.com/watch?v=abc&t=75", None)]


def test_play_by_query_with_a_start_time(ctx, browser, monkeypatch):
    monkeypatch.setattr(extras, "youtube_search", lambda q: [("A", "aaaaaaaaaaa")])
    assert extras.YouTube().run(ctx, "play", query="kedi", at=30).text == "playing: A. opened"
    assert browser.opened == [("https://www.youtube.com/watch?v=aaaaaaaaaaa&t=30", None)]
