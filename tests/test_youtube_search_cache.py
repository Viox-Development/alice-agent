"""The home tools search YouTube for one result; a YouTube search for the same words a minute later must still get
the full list, not the single cached result."""

from __future__ import annotations

import httpx
import pytest

from alice.tools import extras


def page(n: int) -> str:
    return "".join(f'"videoRenderer":{{"videoId":"{i:011d}","title":{{"runs":[{{"text":"V{i}"}}]}}' for i in range(n))


@pytest.fixture
def youtube(monkeypatch):
    state = {"html": page(12), "calls": 0}
    real = httpx.Client

    def fake_client(*a, **k):
        state["calls"] += 1
        return real(transport=httpx.MockTransport(lambda r: httpx.Response(200, text=state["html"])))

    monkeypatch.setattr(extras.httpx, "Client", fake_client)
    extras._YT_CACHE.clear()
    yield state
    extras._YT_CACHE.clear()


def test_one_result_search_does_not_shrink_a_later_full_search(youtube):
    assert [t for t, _ in extras.youtube_search("kedi", 1)] == ["V0"]
    assert [t for t, _ in extras.youtube_search("kedi")] == ["V0", "V1", "V2", "V3", "V4"]
    assert youtube["calls"] == 1  # the second one still comes from the cache


def test_play_index_three_after_a_one_result_search(youtube):
    extras.youtube_search("kedi", 1)
    assert extras.youtube_search("kedi")[2] == ("V2", "00000000002")


def test_asking_for_more_than_is_kept_fetches_again(youtube):
    extras.youtube_search("kedi", 1)
    assert len(extras.youtube_search("kedi", 12)) == 12
    assert youtube["calls"] == 2


def test_short_page_is_served_from_cache_whatever_the_limit(youtube):
    youtube["html"] = page(3)  # all the page had: nothing more to fetch
    extras.youtube_search("kedi", 1)
    assert len(extras.youtube_search("kedi", 8)) == 3
    assert youtube["calls"] == 1


def test_limit_is_still_respected(youtube):
    assert len(extras.youtube_search("kedi", 2)) == 2
    assert len(extras.youtube_search("kedi", 4)) == 4
