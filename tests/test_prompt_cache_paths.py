"""Corner paths of the cache break detector: tool list changes, pruned message keys, diff and log files that cannot be
written."""

from __future__ import annotations

from alice.providers import prompt_cache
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
