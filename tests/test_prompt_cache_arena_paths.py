"""Corner paths of the cache break detector and the LMArena download: tool list changes, pruned message keys, diff and
log files that cannot be written, a broken cache date, retries of a failing page, an empty leaderboard."""

from __future__ import annotations

import inspect

import pytest

from alice.providers import arena, prompt_cache
from alice.providers.prompt_cache import CacheBreakDetector


def tool(name: str, desc: str = "") -> dict:
    return {"type": "function", "function": {"name": name, "description": desc, "parameters": {}}}


def turn(
    det: CacheBreakDetector,
    cached: int,
    tools=None,
    system: str = "sys",
    msgs=None,
    ref: str = "a:m",
    ttl: float = 300.0,
):
    messages = [{"role": "system", "content": system}] + (msgs or [{"role": "user", "content": "hi"}])
    det.before(messages, tools, ref)
    return det.after(cached, ref, ttl)


def test_lite_keeps_plain_values():
    assert prompt_cache._lite(5) == 5
    assert prompt_cache._lite(None) is None
    assert prompt_cache._lite(("a", 1)) == ["a", 1]


def test_after_without_before_is_nothing():
    assert CacheBreakDetector().after(5000, "a:m", 300) is None


def test_tool_added_and_removed_are_named():
    det = CacheBreakDetector()
    turn(det, 10000, tools=[tool("read"), tool("write")])
    brk = turn(det, 100, tools=[tool("read"), tool("search")])
    assert brk is not None and not brk.expected
    assert "tool added: search" in brk.reasons and "tool removed: write" in brk.reasons
    assert det.unexpected == 1


def test_tool_order_change_is_named():
    det = CacheBreakDetector()
    turn(det, 10000, tools=[tool("read"), tool("write")])
    brk = turn(det, 100, tools=[tool("write"), tool("read")])
    assert brk.reasons == ["tool order changed"]


def test_model_switch_alone_is_not_unexpected():
    det = CacheBreakDetector()
    turn(det, 10000, ref="a:m")
    brk = turn(det, 100, ref="b:m")
    assert brk.expected and det.unexpected == 0


def test_old_message_keys_are_pruned():
    det = CacheBreakDetector()
    for i in range(80):  # every turn a brand new history: the identity cache must not grow without end
        turn(det, 0, msgs=[{"role": "user", "content": f"m{i}"}])
    assert len(det._keys) <= 2 * 1 + 64 + 1


def test_system_change_without_log_dir_writes_no_diff():
    det = CacheBreakDetector()
    turn(det, 10000, system="one")
    brk = turn(det, 100, system="two")
    assert brk.diff_path == ""
    assert any(r.startswith("system prompt changed") for r in brk.reasons)


def test_only_old_diffs_are_kept(tmp_path):
    d = tmp_path / "cache-breaks"
    d.mkdir()
    for i in range(25):
        (d / f"2020{i:04d}-000000.diff").write_text("x", encoding="utf-8")
    det = CacheBreakDetector(log_dir=tmp_path)
    turn(det, 10000, system="one")
    brk = turn(det, 100, system="two")
    assert brk.diff_path and len(list(d.glob("*.diff"))) == 20
    assert "cache_breaks.log" in {p.name for p in tmp_path.iterdir()}


def test_unwritable_diff_and_log_do_not_break_the_request(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("not a folder", encoding="utf-8")
    det = CacheBreakDetector(log_dir=blocker)  # mkdir under a file fails with OSError
    turn(det, 10000, system="one")
    brk = turn(det, 100, system="two")
    assert brk is not None and brk.diff_path == ""


def test_age_of_broken_date_is_infinite():
    assert arena.age({"fetched_ts": "yesterday"}) == float("inf")
    assert arena.age({"fetched_ts": None}) == float("inf")


def test_build_skips_names_that_normalize_to_nothing_and_needs_overall():
    rows = [
        {"model_name": "()", "rating": 1400, "category": "overall"},
        {"model_name": "Model X", "rating": 1400, "category": "overall"},
    ]
    assert set(arena.build(rows)) == {"model-x"}
    assert arena.build([{"model_name": "Model X", "rating": 1400, "category": "coding"}]) == {}


class FakeResponse:
    def __init__(self, data, fail: bool = False):
        self.data, self.fail = data, fail

    def raise_for_status(self):
        if self.fail:
            raise RuntimeError("503")

    def json(self):
        return self.data


@pytest.fixture
def real_fetch():
    # The test setup swaps arena.fetch for a guard that refuses the network; the real function is kept inside it.
    return inspect.getclosurevars(arena.fetch).nonlocals["real_fetch"]


def test_own_client_retries_a_failing_page_and_closes(monkeypatch, real_fetch):
    calls, closed, slept = [], [], []
    rows = [
        {"row": {"model_name": "M", "rating": 1400, "category": "overall"}},
        {"row": {"model_name": "N", "rating": 1300, "category": "other"}},
        {"row": "bad"},
    ]

    class Client:
        def __init__(self, timeout):
            assert timeout == arena.TIMEOUT

        def get(self, url, params):
            calls.append(params["offset"])
            if len(calls) == 1:
                return FakeResponse({}, fail=True)  # first try of the first page fails once
            return FakeResponse({"num_rows_total": 1, "rows": rows})

        def close(self):
            closed.append(True)

    monkeypatch.setattr("httpx.Client", Client)
    monkeypatch.setattr(arena.time, "sleep", slept.append)
    got = real_fetch()
    assert got == [rows[0]["row"]]
    assert calls == [0, 0] and slept == [1.5] and closed == [True]


def test_own_client_gives_up_after_four_tries(monkeypatch, real_fetch):
    closed = []

    class Client:
        def __init__(self, timeout):
            pass

        def get(self, url, params):
            return FakeResponse({}, fail=True)

        def close(self):
            closed.append(True)

    monkeypatch.setattr("httpx.Client", Client)
    monkeypatch.setattr(arena.time, "sleep", lambda s: None)
    with pytest.raises(RuntimeError, match="503"):
        real_fetch()
    assert closed == [True]


def test_refresh_keeps_old_data_when_leaderboard_is_empty(tmp_path):
    logs = []
    arena.set_cache({"scores": {"old": {"q": 50}}})
    page = {"num_rows_total": 1, "rows": [{"row": {"model_name": "M", "rating": 1, "category": "coding"}}]}
    data = arena.refresh(logs.append, get=lambda url, params: FakeResponse(page), path=tmp_path / "a.json")
    assert data == {"scores": {"old": {"q": 50}}}
    assert "came back empty" in logs[0] and not (tmp_path / "a.json").exists()


def test_refresh_survives_unwritable_cache(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x", encoding="utf-8")
    page = {"num_rows_total": 1, "rows": [{"row": {"model_name": "M", "rating": 1400, "category": "overall"}}]}
    logs = []
    data = arena.refresh(logs.append, get=lambda url, params: FakeResponse(page), path=blocker / "arena.json")
    assert "m" in data["scores"] and arena.load() is data  # kept in memory even though the file write failed
    assert "updated" in logs[-1]
    assert blocker.read_text(encoding="utf-8") == "x"
