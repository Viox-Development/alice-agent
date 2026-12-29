"""What was read, sent, counted or reviewed is what is said about it: no file overwritten unseen, no review that nobody wrote."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from alice import council, review
from alice.providers.router import UsageTracker
from alice.tools import files
from alice.tools.base import ToolContext, ToolError


@pytest.fixture()
def ctx(tmp_path):
    return ToolContext(cwd=tmp_path, config=SimpleNamespace(agent={}, data={}))


@pytest.mark.parametrize("path", [".", "sub", "sub/a.txt"])
@pytest.mark.parametrize("rg", [True, False])
def test_a_line_found_by_grep_does_not_let_the_file_be_replaced(ctx, tmp_path, monkeypatch, path, rg):
    (tmp_path / "sub").mkdir()
    here, other = tmp_path / "sub" / "a.txt", tmp_path / "a.txt"
    here.write_text("one\nneedle\nthree\n", encoding="utf-8")
    other.write_text("not looked at\n", encoding="utf-8")
    monkeypatch.setattr(files.shutil, "which", lambda name: "rg" if rg else None)
    line = {".": "sub/a.txt:2:needle", "sub": "a.txt:2:needle", "sub/a.txt": "2:needle"}[path]
    monkeypatch.setattr(files.Grep, "_rg", staticmethod(lambda *a, **k: ([line], "")))
    files.Grep().run(ctx, "needle", path=path)
    with pytest.raises(ToolError, match="only part"):
        files.WriteFile().run(ctx, "sub/a.txt", "new")
    files.require_read(ctx, here)  # the lines it saw can be changed
    if path != ".":
        with pytest.raises(ToolError, match="has not been read"):
            files.require_read(ctx, other)


@pytest.mark.parametrize("encoding", ["utf-16", "utf-8-sig", "cp1254"])
def test_a_replaced_file_keeps_its_encoding(ctx, tmp_path, encoding):
    p = tmp_path / "a.txt"
    p.write_text("şu ığdır çöp", encoding=encoding)
    files.mark_read(ctx, p)
    files.WriteFile().run(ctx, "a.txt", "yeni ğüşı")
    assert p.read_text(encoding=encoding) == "yeni ğüşı"


def test_a_new_powershell_script_can_be_read_by_windows_powershell(ctx, tmp_path):
    files.WriteFile().run(ctx, "a.ps1", "Write-Host 'ğ'")
    files.WriteFile().run(ctx, "b.py", "x = 'ğ'")
    assert (tmp_path / "a.ps1").read_bytes().startswith(b"\xef\xbb\xbf")
    assert not (tmp_path / "b.py").read_bytes().startswith(b"\xef\xbb\xbf")


class Reviewer:
    halt_reason = ""

    def __init__(self, answer, why=""):
        self.answer, self.halt_reason = answer, why

    def run_turn(self, *_a, **_k):
        return self.answer


def test_a_review_that_nobody_wrote_is_no_clean_review(monkeypatch, tmp_path):
    monkeypatch.setattr(review, "_agent", lambda *a: Reviewer("No model answered.", "error"))
    for focus in ("bugs", "deep"):
        with pytest.raises(review.NoAnswer):
            review.review(None, None, tmp_path, "t", "diff", focus)
    monkeypatch.setattr(review, "_agent", lambda *a: Reviewer('{"findings": []}'))
    assert "no verified problems" in review.report(review.review(None, None, tmp_path, "t", "diff"))


def test_a_deep_review_says_which_part_is_missing(monkeypatch, tmp_path):
    def one(_cfg, _router, _cwd, _title, _diff, focus, _live=None):
        if focus == review.DEEP[0]:
            raise review.NoAnswer("x")
        return []

    monkeypatch.setattr(review, "_review_one", one)
    assert f"NOT reviewed for: {review.DEEP[0]}" in review.report(review.review(None, None, tmp_path, "t", "d", "deep"))


def test_a_plan_nobody_voted_on_is_not_approved():
    assert council.plan_decision(council.tally([], []), [])["decision"] == "contested"


def test_two_programs_count_in_one_file(tmp_path):
    p = tmp_path / "usage.json"
    core, app = UsageTracker(p), UsageTracker(p)
    for t in (core, app, core):
        t.record("m", {"prompt_tokens": 5}, True)
    (day,) = json.loads(p.read_text(encoding="utf-8")).values()
    assert day["m"]["requests"] == 3 and day["m"]["prompt_tokens"] == 15


def test_stop_rests_the_lasting_rules_and_keeps_them(monkeypatch):
    from alice import standing
    from alice.voice.one_model_bar import Rules

    kept = []
    monkeypatch.setattr(standing, "live_rows", lambda: [("a", "1")])
    monkeypatch.setattr(standing, "save_live", kept.append)
    r = Rules()
    r.rest()
    r.add("b", "2")
    assert r.rows == [("b", "2")] and kept[-1] == [("a", "1"), ("b", "2")]
