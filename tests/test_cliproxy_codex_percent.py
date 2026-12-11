"""ChatGPT (Codex) accounts report quota as a percentage (X-Codex-*-Used-Percent: "1" means 1%), unlike Claude's
utilization fraction ("0.01"). A lightly used Codex account must not show as full."""

from __future__ import annotations

import time

import pytest

from alice.app import cliproxy


def codex(used: str, prefix: str = "X-Codex-Primary") -> dict:
    return {"signals": {f"{prefix}-Used-Percent": used, f"{prefix}-Reset-At": str(time.time() + 3600)}}


@pytest.mark.parametrize("used, percent", [("0", 0), ("0.4", 0), ("0.6", 1), ("1", 1), ("1.0", 1), ("46", 46),
                                           ("100", 100)])
def test_codex_used_percent_is_a_percentage(used, percent):
    assert cliproxy._quota_summary(codex(used))["percent"] == percent


def test_a_lightly_used_codex_account_is_not_the_busiest_window():
    q = codex("1")
    q["signals"].update({"X-Codex-Secondary-Used-Percent": "30", "X-Codex-Secondary-Reset-At": str(time.time() + 9e4)})
    s = cliproxy._quota_summary(q)
    assert s["percent"] == 30 and s["label"] == "week"
    assert [w["percent"] for w in s["windows"]] == [1, 30]


def test_background_work_still_sees_codex_room():
    files = [{"id": "codex-1.json", "provider": "codex", "status": "active", "quota": codex("1")}]
    assert cliproxy.groups_used(lambda: {"files": files}) == {"codex": 1}


def test_claude_utilization_stays_a_fraction():
    sig = {"signals": {"Anthropic-Ratelimit-Unified-5h-Utilization": "0.93",
                       "Anthropic-Ratelimit-Unified-5h-Reset": str(time.time() + 900)}}
    assert cliproxy._quota_summary(sig)["percent"] == 93


def test_unreadable_utilization_is_skipped():
    sig = {"signals": {"Anthropic-Ratelimit-Unified-5h-Utilization": "n/a",
                       "X-Codex-Primary-Used-Percent": "12", "X-Codex-Primary-Reset-At": str(time.time() + 60)}}
    assert [w["label"] for w in cliproxy._quota_summary(sig)["windows"]] == ["short term"]
