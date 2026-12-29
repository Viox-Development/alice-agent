"""Tools say what really happened and what they left out."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from alice.tools import findfiles as ff
from alice.tools import patch


def _ctx(tmp_path):
    return SimpleNamespace(cwd=tmp_path, resolve=lambda value: tmp_path / value)


def test_a_hunk_of_only_new_lines_without_an_anchor_goes_to_the_end():
    ops = patch.parse_patch("*** Begin Patch\n*** Update File: a.py\n@@\n+last = 3\n*** End Patch")
    assert patch.apply_chunks("first = 1\nsecond = 2\n", ops[0].chunks, "a.py") == "first = 1\nsecond = 2\nlast = 3\n"


def test_new_lines_at_the_end_do_not_hide_the_lines_a_later_hunk_changes():
    ops = patch.parse_patch("*** Begin Patch\n*** Update File: a.py\n@@\n+last = 3\n@@\n-first = 1\n+first = 0\n*** End Patch")
    assert patch.apply_chunks("first = 1\nsecond = 2\n", ops[0].chunks, "a.py") == "first = 0\nsecond = 2\nlast = 3\n"


def test_tidy_counts_what_moved_and_names_what_did_not(monkeypatch, tmp_path):
    for name in ("a.pdf", "b.pdf"):
        (tmp_path / name).write_bytes(b"x")
    plan = [(tmp_path / name, tmp_path / "Belgeler" / name) for name in ("a.pdf", "b.pdf")]
    monkeypatch.setattr(ff, "tidy_plan", lambda folder=None: plan)
    real = ff.shutil.move

    def move(src, dest):
        if src.endswith("b.pdf"):
            raise PermissionError("in use")
        return real(src, dest)

    monkeypatch.setattr(ff.shutil, "move", move)
    text = ff.FindFiles().run(_ctx(tmp_path), "tidy", apply=True).text
    assert "1 files moved (Belgeler 1)" in text and "1 NOT moved" in text and "b.pdf" in text


@pytest.mark.parametrize("action", ["downloads", "search", "recent"])
def test_a_list_of_files_that_was_cut_says_so(monkeypatch, tmp_path, action):
    for i in range(25):
        (tmp_path / f"note{i}.txt").write_text("x", encoding="utf-8")
    monkeypatch.setattr(ff, "downloads_dir", lambda: tmp_path)
    monkeypatch.setattr(ff, "search_roots", lambda: [tmp_path])
    monkeypatch.setattr(ff, "_lnk_target", lambda lnk: tmp_path / lnk.stem)
    recent_dir = tmp_path / "Microsoft" / "Windows" / "Recent"
    recent_dir.mkdir(parents=True)
    for i in range(25):
        (recent_dir / f"note{i}.txt.lnk").write_bytes(b"")
    monkeypatch.setenv("APPDATA", str(tmp_path))
    assert "of 25 matches" in ff.FindFiles().run(_ctx(tmp_path), action, "note", "metin").text
