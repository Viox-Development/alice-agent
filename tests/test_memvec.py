"""alice/memvec.py: the query vector cache in Embedder.query, with a fake embeddings endpoint."""

from __future__ import annotations

import time
from types import SimpleNamespace

import pytest

from alice import memvec
from alice.memvec import QUERY_CACHE, Embedder, RateLimited


class FakeClient:
    """Stands in for httpx: answers /embeddings with one vector per input and counts the requests."""

    def __init__(self, status: int = 200):
        self.status = status
        self.inputs: list[list[str]] = []

    def post(self, url, json, headers, timeout):
        self.inputs.append(list(json["input"]))
        if self.status != 200:
            return SimpleNamespace(status_code=self.status, text="quota exceeded", json=lambda: {})
        data = [{"index": i, "embedding": [float(len(t)), 1.0]} for i, t in enumerate(json["input"])]
        return SimpleNamespace(status_code=200, text="", json=lambda: {"data": data})


def make(client: FakeClient) -> Embedder:
    return Embedder("https://embed.test/v1/", "sk-test-0000", "test-embedding", client=client)


def test_first_query_embeds_and_repeat_comes_from_the_cache():
    client = FakeClient()
    e = make(client)
    first = e.query("Unity projem")
    assert client.inputs == [["Unity projem"]]
    assert first == pytest.approx(memvec.normalize([12.0, 1.0]))
    assert e.query("Unity projem") is first
    assert len(client.inputs) == 1


def test_query_whitespace_is_normalized_before_the_cache():
    client = FakeClient()
    e = make(client)
    e.query("  Unity \n projem ")
    e.query("Unity projem")
    assert client.inputs == [["Unity projem"]]


def test_query_text_is_cut_to_2000_characters():
    client = FakeClient()
    e = make(client)
    e.query("a" * 3000)
    e.query("a" * 2500)  # the same first 2000 characters: a cache hit
    assert client.inputs == [["a" * 2000]]


def test_cache_keeps_only_the_most_recent_queries():
    client = FakeClient()
    e = make(client)
    for i in range(QUERY_CACHE):
        e.query(f"q{i}")
    e.query("q0")  # used again: now the most recent, so q1 is the oldest
    e.query("one more")
    assert len(e._cache) == QUERY_CACHE
    assert "q0" in e._cache and "q1" not in e._cache
    n = len(client.inputs)
    e.query("q0")
    assert len(client.inputs) == n
    e.query("q1")
    assert client.inputs[-1] == ["q1"]


# down_until is time.monotonic() + wait. On Windows the clock moves in ~16 ms steps, so it can read the same value twice,
# and (t + 70.0) - t is then 70.00000000000003 in floating point: allow for that rounding, not for a longer wait.
CLOCK_SLACK = 1e-6


def test_failing_embedder_raises_caches_nothing_and_backs_off():
    client = FakeClient(status=500)
    e = make(client)
    with pytest.raises(RuntimeError, match="HTTP 500"):
        e.query("Unity projem")
    assert e._cache == {}
    assert not e.available
    assert e.cooldown - 5 < e.down_until - time.monotonic() <= e.cooldown + CLOCK_SLACK
    # While it is off, the next query fails at once without another request.
    with pytest.raises(RuntimeError, match="temporarily off"):
        e.query("Unity projem")
    assert len(client.inputs) == 1
    e.down_until = 0.0  # the cooldown is over (time.monotonic is not patched: it is the process-wide clock)
    client.status = 200
    assert e.query("Unity projem") == pytest.approx(memvec.normalize([12.0, 1.0]))


def test_rate_limited_embedder_waits_a_minute_not_the_full_cooldown():
    e = make(FakeClient(status=429))
    with pytest.raises(RateLimited):
        e.query("Unity projem")
    assert memvec.RATE_WAIT - 5 < e.down_until - time.monotonic() <= memvec.RATE_WAIT + CLOCK_SLACK
    assert memvec.RATE_WAIT < e.cooldown
